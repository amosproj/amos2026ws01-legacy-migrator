"""Tests for scripts/work_package.py."""
from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import work_package

SAMPLE_TEMPLATE = textwrap.dedent(
    """\
    # #{{ISSUE}} {{TITLE}}

    Issue: {{ISSUE_URL}} · Branch: `{{BRANCH}}` · Base: `{{BASE}}`

    ## Ticket

    {{TICKET}}

    ## Current state

    Status: not started
    Next step: read the ticket above.
    Blockers: none

    ## Plan

    <!-- Small steps. -->
    - [ ] 1. Reproduce the behaviour
    - [ ] 2. Refactor safely

    ## Decisions

    <!-- Date – decision – why. -->

    ## Validation log

    <!-- Date – directory and command – result. -->

    ## Noticed, out of scope

    <!-- Unrelated issues. -->
    """
)


def run_git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def make_fake_gh(bin_dir: Path, payload: dict | None, *, auth_ok: bool = True) -> Path:
    """Create a fake `gh` CLI script that logs invocations and returns JSON."""
    log_file = bin_dir / "gh_calls.log"
    payload_file = bin_dir / "gh_payload.json"
    if payload is not None:
        payload_file.write_text(json.dumps(payload), encoding="utf-8")

    script = textwrap.dedent(
        f"""\
        #!{sys.executable}
        import sys
        from pathlib import Path

        args = sys.argv[1:]
        with Path({str(log_file)!r}).open("a", encoding="utf-8") as fh:
            fh.write(" ".join(args) + "\\n")

        if args[:2] == ["auth", "status"]:
            raise SystemExit(0 if {auth_ok!r} else 1)

        if args[:2] == ["issue", "view"]:
            payload_path = Path({str(payload_file)!r})
            if not payload_path.exists():
                sys.stderr.write("issue not found\\n")
                raise SystemExit(1)
            sys.stdout.write(payload_path.read_text(encoding="utf-8"))
            raise SystemExit(0)

        sys.stderr.write(f"unexpected gh args: {{args}}\\n")
        raise SystemExit(2)
        """
    )
    gh_path = bin_dir / "gh"
    gh_path.write_text(script, encoding="utf-8")
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IEXEC)
    return log_file


class PureHelperTests(unittest.TestCase):
    def test_slugify_strips_conventional_prefix_case_insensitively(self) -> None:
        self.assertEqual(
            work_package.build_branch_name(152, "refactor(backend): Extract Source Lookup"),
            "152-extract-source-lookup",
        )
        self.assertEqual(
            work_package.build_branch_name(152, "Refactor(API): Clean up routes!"),
            "152-clean-up-routes",
        )

    def test_slugify_truncates_without_trailing_hyphen(self) -> None:
        title = "a" * 49 + " " + "bbbb"
        branch = work_package.build_branch_name(42, title)
        self.assertEqual(branch, "42-" + "a" * 49)
        self.assertFalse(branch.endswith("-"))

    def test_slugify_handles_empty_slug_without_trailing_hyphen(self) -> None:
        self.assertEqual(work_package.build_branch_name(77, "fix: !!!"), "77")

    def test_demote_markdown_headings_respects_fences_and_caps_at_h6(self) -> None:
        raw = (
            "# Title\r\n"
            "##### Deep heading\r\n"
            "```bash\r\n"
            "# shell comment\r\n"
            "```\r\n"
            "~~~yaml\r\n"
            "## yaml comment\r\n"
            "~~~\r\n"
            "````markdown\r\n"
            "```bash\r\n"
            "# still inside 4-backtick fence\r\n"
            "```\r\n"
            "````\r\n"
            "## After fences\r\n"
        )
        demoted = work_package.demote_markdown_headings(raw, 2)
        self.assertNotIn("\r", demoted)
        self.assertIn("### Title\n", demoted)
        self.assertIn("###### Deep heading\n", demoted)
        self.assertNotIn("#######", demoted)
        self.assertIn("# shell comment\n", demoted)
        self.assertIn("## yaml comment\n", demoted)
        self.assertIn("# still inside 4-backtick fence\n", demoted)
        self.assertIn("#### After fences\n", demoted)

    def test_find_work_package_comment_matches_tolerantly_and_picks_last(self) -> None:
        comments = [
            {"body": "Regular comment"},
            {"body": "\r\n  ## Refactoring work package\r\n\r\n### Problem\r\nOld"},
            {"body": "\n## Refactoring work package\n\n### Problem\nLatest"},
        ]
        found = work_package.find_work_package_comment(comments)
        self.assertEqual(found, "## Refactoring work package\n\n### Problem\nLatest")

    def test_find_work_package_comment_returns_none_when_absent(self) -> None:
        self.assertIsNone(work_package.find_work_package_comment([{"body": "Hello"}]))

    def test_extract_handoff_summary_parses_sections_and_unchecked_items(self) -> None:
        doc = textwrap.dedent(
            """\
            # #152 Extract lookup

            ## Plan

            <!-- example:
            - [ ] ignored inside html comment
            -->
            ```markdown
            - [ ] ignored inside code fence
            ```
            - [x] 1. Add characterization test
            - [ ] 2. Remove duplicate helper

            ## Decisions

            <!-- Date – decision – why. -->
            - 2026-12-01 – Keep `SourceSpan` unchanged – avoids breaking Neo4j queries.

            ## Validation log

            <!-- Date – command – result. -->
            - 2026-12-01 – `cd backend && uv run pytest` – 42 passed.

            ## Noticed, out of scope

            <!-- Problems found along the way. -->
            """
        )
        unchecked, summary = work_package.extract_handoff_summary(doc)
        self.assertEqual(unchecked, ["2. Remove duplicate helper"])
        self.assertIn("Keep `SourceSpan` unchanged", summary)
        self.assertIn("42 passed", summary)
        self.assertIn("## Noticed, out of scope\n\n_None recorded._", summary)
        self.assertNotIn("<!--", summary)


class GitWorkflowTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.origin = root / "origin.git"
        self.repo = root / "repo"

        run_git(root, "init", "--bare", str(self.origin))
        run_git(root, "clone", str(self.origin), str(self.repo))
        run_git(self.repo, "config", "user.name", "Test Dev")
        run_git(self.repo, "config", "user.email", "test@example.com")
        run_git(self.repo, "checkout", "-b", "develop")

        template_path = self.repo / work_package.TEMPLATE_REL_PATH
        template_path.parent.mkdir(parents=True, exist_ok=True)
        template_path.write_text(SAMPLE_TEMPLATE, encoding="utf-8")
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        run_git(self.repo, "add", ".")
        run_git(self.repo, "commit", "-s", "-m", "chore: initial develop")
        run_git(self.repo, "push", "-u", "origin", "develop")

    def run_cli(
        self,
        args: list[str],
        *,
        path_prefix: Path | None = None,
        hide_gh: bool = True,
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        old_cwd = os.getcwd()
        old_path = os.environ.get("PATH", "")
        try:
            os.chdir(self.repo)
            if path_prefix is not None:
                os.environ["PATH"] = f"{path_prefix}{os.pathsep}{old_path}"
            elif hide_gh:
                # Filter out directories containing a real gh binary, keeping git/system tools
                # by shadowing gh with a failing stub in a temp dir.
                stub_dir = Path(self.tmp.name) / "no_gh_bin"
                stub_dir.mkdir(exist_ok=True)
                make_fake_gh(stub_dir, None, auth_ok=False)
                os.environ["PATH"] = f"{stub_dir}{os.pathsep}{old_path}"
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = work_package.main(args)
        finally:
            os.chdir(old_cwd)
            os.environ["PATH"] = old_path
        return code, stdout.getvalue(), stderr.getvalue()


class StartCommandTests(GitWorkflowTestCase):
    def test_start_without_gh_creates_branch_and_uncommitted_tracking_file(self) -> None:
        head_before = run_git(self.repo, "rev-parse", "HEAD")
        code, out, err = self.run_cli(
            ["start", "152", "refactor(backend): Extract / & | lookup"]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            run_git(self.repo, "branch", "--show-current"),
            "152-extract-lookup",
        )
        # No auto-commit on start
        self.assertEqual(run_git(self.repo, "rev-parse", "HEAD"), head_before)
        # Branch does not track origin/develop
        upstream = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "@{upstream}"],
            cwd=self.repo,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(upstream.returncode, 0)

        work_file = self.repo / ".work" / "152-extract-lookup.md"
        self.assertTrue(work_file.exists())
        content = work_file.read_text(encoding="utf-8")
        self.assertIn("# #152 refactor(backend): Extract / & | lookup", content)
        self.assertIn("### Issue description", content)
        self.assertIn("### Refactoring work package", content)
        self.assertIn("paste the issue description", out.lower())

    def test_start_without_gh_requires_title(self) -> None:
        code, _out, err = self.run_cli(["start", "152"])
        self.assertNotEqual(code, 0)
        self.assertIn("title", err.lower())
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")

    def test_start_refuses_existing_local_branch(self) -> None:
        run_git(self.repo, "checkout", "-b", "152-demo-task")
        run_git(self.repo, "checkout", "develop")

        code, _out, err = self.run_cli(["start", "152", "Demo task"])
        self.assertNotEqual(code, 0)
        self.assertIn("152-demo-task", err)
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")

    def test_start_refuses_unfetched_remote_branch(self) -> None:
        # Simulate a teammate pushing a branch directly to origin from another clone
        # so self.repo has no local refs/remotes/origin/152-demo-task entry yet.
        other_clone = Path(self.tmp.name) / "teammate_clone"
        run_git(Path(self.tmp.name), "clone", str(self.origin), str(other_clone))
        run_git(other_clone, "config", "user.name", "Teammate")
        run_git(other_clone, "config", "user.email", "teammate@example.com")
        run_git(other_clone, "checkout", "develop")
        run_git(other_clone, "checkout", "-b", "152-demo-task")
        run_git(other_clone, "push", "origin", "152-demo-task")

        code, _out, err = self.run_cli(["start", "152", "Demo task"])
        self.assertNotEqual(code, 0)
        self.assertIn("origin/152-demo-task", err)
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")

    def test_render_tracking_file_does_not_reexpand_tokens_in_values(self) -> None:
        rendered = work_package.render_tracking_file(
            SAMPLE_TEMPLATE,
            issue=99,
            title="Fix {{TICKET}} token",
            issue_url="https://example.invalid/99",
            branch="99-fix-ticket-token",
            base_ref="develop@abc1234",
            ticket_section="Actual ticket body",
        )
        self.assertIn("# #99 Fix {{TICKET}} token", rendered)
        self.assertIn("## Ticket\n\nActual ticket body", rendered)

    def test_start_works_when_invoked_from_subdirectory(self) -> None:
        subdir = self.repo / "nested" / "dir"
        subdir.mkdir(parents=True)
        old_cwd = os.getcwd()
        try:
            os.chdir(subdir)
            stdout = io.StringIO()
            stderr = io.StringIO()
            stub_dir = Path(self.tmp.name) / "no_gh_subdir"
            stub_dir.mkdir(exist_ok=True)
            make_fake_gh(stub_dir, None, auth_ok=False)
            old_path = os.environ.get("PATH", "")
            os.environ["PATH"] = f"{stub_dir}{os.pathsep}{old_path}"
            try:
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    code = work_package.main(["start", "170", "Subdir check"])
            finally:
                os.environ["PATH"] = old_path
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertTrue((self.repo / ".work" / "170-subdir-check.md").exists())

    def test_start_refuses_dirty_tracked_files(self) -> None:
        (self.repo / "README.md").write_text("# Changed\n", encoding="utf-8")
        code, _out, err = self.run_cli(["start", "152", "Demo task"])
        self.assertNotEqual(code, 0)
        self.assertIn("uncommitted changes", err.lower())
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")

    def test_start_refuses_before_switching_when_template_missing_on_base(self) -> None:
        run_git(self.repo, "checkout", "-b", "old-base")
        run_git(self.repo, "rm", work_package.TEMPLATE_REL_PATH)
        run_git(self.repo, "commit", "-s", "-m", "chore: drop template")
        run_git(self.repo, "push", "origin", "old-base")
        run_git(self.repo, "checkout", "develop")

        code, _out, err = self.run_cli(
            ["start", "152", "Demo task", "--base", "old-base"]
        )
        self.assertNotEqual(code, 0)
        self.assertIn("template", err.lower())
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")
        branches = run_git(self.repo, "branch", "--list", "152-demo-task")
        self.assertEqual(branches, "")

    def test_start_refuses_to_overwrite_existing_untracked_work_file(self) -> None:
        existing = self.repo / ".work" / "152-demo-task.md"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text("my precious notes\n", encoding="utf-8")

        code, _out, err = self.run_cli(["start", "152", "Demo task"])
        self.assertNotEqual(code, 0)
        self.assertIn("already exists", err.lower())
        self.assertEqual(existing.read_text(encoding="utf-8"), "my precious notes\n")
        self.assertEqual(run_git(self.repo, "branch", "--show-current"), "develop")

    def test_start_with_gh_uses_single_view_call_and_does_not_autocommit(self) -> None:
        gh_dir = Path(self.tmp.name) / "gh_full"
        gh_dir.mkdir()
        payload = {
            "title": "refactor(chat): Unify lookup",
            "body": "## User story\r\nKeep behaviour.\r\n```bash\r\n# keep hash\r\n```",
            "comments": [
                {
                    "body": "\r\n## Refactoring work package\r\n\r\n### Problem\r\nDuplicate logic.\r\n"
                }
            ],
        }
        log_file = make_fake_gh(gh_dir, payload, auth_ok=True)
        head_before = run_git(self.repo, "rev-parse", "HEAD")

        code, out, err = self.run_cli(["start", "152"], path_prefix=gh_dir)
        self.assertEqual(code, 0, err)
        self.assertEqual(run_git(self.repo, "rev-parse", "HEAD"), head_before)

        calls = log_file.read_text(encoding="utf-8").splitlines()
        issue_view_calls = [line for line in calls if line.startswith("issue view")]
        self.assertEqual(len(issue_view_calls), 1)

        content = (self.repo / ".work" / "152-unify-lookup.md").read_text(encoding="utf-8")
        self.assertNotIn("\r", content)
        self.assertIn("#### User story", content)
        self.assertIn("# keep hash", content)
        self.assertIn("### Refactoring work package", content)
        self.assertIn("#### Problem\nDuplicate logic.", content)
        self.assertIn("filled from github", out.lower())

    def test_start_with_gh_preserves_description_when_comment_missing(self) -> None:
        gh_dir = Path(self.tmp.name) / "gh_partial"
        gh_dir.mkdir()
        payload = {
            "title": "Improve error handling",
            "body": "## User story\nClear errors.",
            "comments": [{"body": "Just a discussion comment"}],
        }
        make_fake_gh(gh_dir, payload, auth_ok=True)

        code, out, err = self.run_cli(["start", "160"], path_prefix=gh_dir)
        self.assertEqual(code, 0)
        self.assertIn("Refactoring work package", err)
        content = (self.repo / ".work" / "160-improve-error-handling.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("#### User story\nClear errors.", content)
        self.assertIn("### Refactoring work package", content)
        self.assertIn("paste the", content.lower())
        self.assertIn("work package comment", out.lower())


class FinishCommandTests(GitWorkflowTestCase):
    def _create_feature_branch_with_work_file(self, *, plan_checked: bool) -> Path:
        run_git(self.repo, "checkout", "-b", "152-extract-lookup")
        work_file = self.repo / ".work" / "152-extract-lookup.md"
        work_file.parent.mkdir(parents=True, exist_ok=True)
        mark = "x" if plan_checked else " "
        work_file.write_text(
            textwrap.dedent(
                f"""\
                # #152 Extract lookup

                ## Plan

                - [x] 1. Add test
                - [{mark}] 2. Extract helper

                ## Decisions

                <!-- Date – decision – why. -->
                - 2026-12-01 – Reuse shared parser – avoids divergence.

                ## Validation log

                <!-- Date – command – result. -->
                - 2026-12-01 – `uv run pytest` – 12 passed.

                ## Noticed, out of scope

                <!-- Problems found along the way. -->
                - Stale timeout constant in `config.py`.
                """
            ),
            encoding="utf-8",
        )
        run_git(self.repo, "add", ".work/152-extract-lookup.md")
        run_git(self.repo, "commit", "-s", "-m", "chore: start work package #152")
        return work_file

    def test_finish_refuses_on_develop(self) -> None:
        code, _out, err = self.run_cli(["finish"])
        self.assertNotEqual(code, 0)
        self.assertIn("develop", err.lower())

    def test_finish_refuses_when_no_tracked_work_files(self) -> None:
        run_git(self.repo, "checkout", "-b", "152-extract-lookup")
        code, _out, err = self.run_cli(["finish"])
        self.assertNotEqual(code, 0)
        self.assertIn(".work/", err)

    def test_finish_refuses_when_work_file_has_uncommitted_edits(self) -> None:
        work_file = self._create_feature_branch_with_work_file(plan_checked=True)
        work_file.write_text(work_file.read_text(encoding="utf-8") + "\nExtra note\n", encoding="utf-8")

        code, _out, err = self.run_cli(["finish"])
        self.assertNotEqual(code, 0)
        self.assertIn("uncommitted", err.lower())
        self.assertTrue(work_file.exists())

    def test_finish_blocks_on_unchecked_plan_items_without_force(self) -> None:
        work_file = self._create_feature_branch_with_work_file(plan_checked=False)
        code, _out, err = self.run_cli(["finish"])
        self.assertNotEqual(code, 0)
        self.assertIn("--force", err)
        self.assertIn("2. Extract helper", err)
        self.assertTrue(work_file.exists())

    def test_finish_dry_run_prints_summary_without_modifying_git(self) -> None:
        work_file = self._create_feature_branch_with_work_file(plan_checked=False)
        head_before = run_git(self.repo, "rev-parse", "HEAD")

        code, out, err = self.run_cli(["finish", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("Reuse shared parser", out)
        self.assertIn("12 passed", out)
        self.assertIn("Stale timeout constant", out)
        self.assertIn("2. Extract helper", err)
        self.assertTrue(work_file.exists())
        self.assertEqual(run_git(self.repo, "rev-parse", "HEAD"), head_before)

    def test_finish_extracts_summary_removes_work_and_keeps_unrelated_staged_files(self) -> None:
        work_file = self._create_feature_branch_with_work_file(plan_checked=True)
        # Stage an unrelated file to verify finish only commits .work/ removal.
        other = self.repo / "unrelated.txt"
        other.write_text("keep staged\n", encoding="utf-8")
        run_git(self.repo, "add", "unrelated.txt")
        # Leave an untracked scratch file inside .work/ to ensure it isn't deleted.
        untracked = self.repo / ".work" / "local-scratch.txt"
        untracked.write_text("local only\n", encoding="utf-8")

        code, out, err = self.run_cli(["finish"])
        self.assertEqual(code, 0, err)
        self.assertIn("## Decisions", out)
        self.assertIn("Reuse shared parser", out)
        self.assertIn("## Validation log", out)
        self.assertIn("12 passed", out)
        self.assertIn("## Noticed, out of scope", out)
        self.assertIn("Stale timeout constant", out)
        self.assertIn("local-scratch.txt", err)

        self.assertFalse(work_file.exists())
        self.assertTrue(untracked.exists())
        self.assertEqual(run_git(self.repo, "ls-files", ".work"), "")

        commit_msg = run_git(self.repo, "log", "-1", "--format=%B")
        self.assertIn("chore: remove work package tracking file (#152)", commit_msg)
        self.assertIn("Signed-off-by: Test Dev <test@example.com>", commit_msg)

        committed_files = run_git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD")
        self.assertEqual(committed_files, ".work/152-extract-lookup.md")
        # Unrelated file is still staged and not committed.
        self.assertIn("A  unrelated.txt", run_git(self.repo, "status", "--porcelain"))

    def test_finish_force_proceeds_with_unchecked_plan_items(self) -> None:
        work_file = self._create_feature_branch_with_work_file(plan_checked=False)
        code, out, err = self.run_cli(["finish", "--force"])
        self.assertEqual(code, 0)
        self.assertIn("2. Extract helper", err)
        self.assertIn("Reuse shared parser", out)
        self.assertFalse(work_file.exists())


if __name__ == "__main__":
    unittest.main()
