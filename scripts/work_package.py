#!/usr/bin/env python3
"""Start and finish ticket work packages (.work/<branch>.md).

Usage (from anywhere inside the repository):
  python3 scripts/work_package.py start <issue-number> ["<issue title>"] [--base develop]
  python3 scripts/work_package.py finish [--dry-run] [--force]

On Windows, run with `python` or `py` instead of `python3`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_URL = "https://github.com/amosproj/amos2026ws01-legacy-migrator"
TEMPLATE_REL_PATH = "Documentation/development/tracking-file-template.md"
PROTECTED_BRANCHES = frozenset({"develop", "main"})
HANDOFF_SECTIONS = ("Decisions", "Validation log", "Noticed, out of scope")

_CONVENTIONAL_PREFIX_RE = re.compile(r"^[a-z]+(?:\([^)]*\))?:\s*", re.IGNORECASE)
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})(\s+.*)$")
_WORK_PACKAGE_HEADING_RE = re.compile(
    r"^##\s+Refactoring work package(?:\s|$)", re.IGNORECASE
)
_UNCHECKED_ITEM_RE = re.compile(r"^\s*-\s*\[\s\]\s+(.+?)\s*$")
_ISSUE_FROM_BRANCH_RE = re.compile(r"^(\d+)(?:-|$)")


class WorkPackageError(Exception):
    """Expected operational error that should be shown cleanly without a traceback."""


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def slugify_title(title: str, max_len: int = 50) -> str:
    cleaned = _CONVENTIONAL_PREFIX_RE.sub("", title.strip())
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned.lower()).strip("-")
    return slug[:max_len].rstrip("-")


def build_branch_name(issue: int, title: str) -> str:
    slug = slugify_title(title)
    return f"{issue}-{slug}" if slug else str(issue)


def _fence_transition(line: str, active_fence: tuple[str, int] | None) -> tuple[str, int] | None:
    stripped = line.lstrip()
    if active_fence is None:
        match = _FENCE_OPEN_RE.match(line)
        if match:
            token = match.group(1)
            return token[0], len(token)
        return None
    char, length = active_fence
    if re.match(rf"^{re.escape(char)}{{{length},}}\s*$", stripped):
        return None
    return active_fence


def demote_markdown_headings(text: str, levels: int) -> str:
    normalized = normalize_newlines(text)
    if not normalized:
        return ""
    output: list[str] = []
    active_fence: tuple[str, int] | None = None
    for line in normalized.split("\n"):
        next_fence = _fence_transition(line, active_fence)
        if next_fence != active_fence:
            active_fence = next_fence
            output.append(line)
            continue
        if active_fence is None:
            match = _HEADING_RE.match(line)
            if match:
                hashes = "#" * min(6, len(match.group(1)) + levels)
                line = f"{hashes}{match.group(2)}"
        output.append(line)
    return "\n".join(output)


def find_work_package_comment(comments: list[dict]) -> str | None:
    matched: str | None = None
    for entry in comments:
        body = entry.get("body")
        if not isinstance(body, str):
            continue
        cleaned = normalize_newlines(body).strip()
        if _WORK_PACKAGE_HEADING_RE.match(cleaned):
            matched = cleaned
    return matched


def build_ticket_section(
    issue_url: str,
    description: str | None,
    work_package_comment: str | None,
) -> tuple[str, str]:
    if description is None:
        placeholder = (
            f"<!-- Paste the issue description and the \"Refactoring work package\" comment from\n"
            f"{issue_url} below, then delete this comment. -->\n\n"
            "### Issue description\n\n"
            "### Refactoring work package"
        )
        return placeholder, "empty"

    desc_clean = normalize_newlines(description).strip()
    desc_block = (
        demote_markdown_headings(desc_clean, 2)
        if desc_clean
        else "_No issue description provided._"
    )
    if work_package_comment is not None:
        comment_block = demote_markdown_headings(work_package_comment.strip(), 1)
        return f"### Issue description\n\n{desc_block}\n\n{comment_block}", "full"

    missing_comment = (
        f"<!-- Paste the \"Refactoring work package\" comment from\n"
        f"{issue_url} below, then delete this comment. -->\n\n"
        "### Refactoring work package"
    )
    return f"### Issue description\n\n{desc_block}\n\n{missing_comment}", "description_only"


_TEMPLATE_TOKEN_RE = re.compile(r"\{\{(?:ISSUE|TITLE|ISSUE_URL|BRANCH|BASE|TICKET)\}\}")


def render_tracking_file(
    template_text: str,
    *,
    issue: int,
    title: str,
    issue_url: str,
    branch: str,
    base_ref: str,
    ticket_section: str,
) -> str:
    single_line_title = " ".join(title.splitlines()).strip()
    rendered = normalize_newlines(template_text)
    replacements = {
        "{{ISSUE}}": str(issue),
        "{{TITLE}}": single_line_title,
        "{{ISSUE_URL}}": issue_url,
        "{{BRANCH}}": branch,
        "{{BASE}}": base_ref,
        "{{TICKET}}": ticket_section,
    }
    return _TEMPLATE_TOKEN_RE.sub(lambda match: replacements[match.group(0)], rendered)


def _strip_html_comments_outside_fences(text: str) -> str:
    output: list[str] = []
    active_fence: tuple[str, int] | None = None
    in_html_comment = False

    for line in text.split("\n"):
        next_fence = _fence_transition(line, active_fence)
        if not in_html_comment and next_fence != active_fence:
            active_fence = next_fence
            output.append(line)
            continue
        if active_fence is not None:
            output.append(line)
            continue

        remaining = line
        kept_parts: list[str] = []
        while remaining:
            if in_html_comment:
                end = remaining.find("-->")
                if end == -1:
                    remaining = ""
                else:
                    in_html_comment = False
                    remaining = remaining[end + 3 :]
            else:
                start = remaining.find("<!--")
                if start == -1:
                    kept_parts.append(remaining)
                    remaining = ""
                else:
                    kept_parts.append(remaining[:start])
                    after = remaining[start + 4 :]
                    end = after.find("-->")
                    if end == -1:
                        in_html_comment = True
                        remaining = ""
                    else:
                        remaining = after[end + 3 :]
        cleaned_line = "".join(kept_parts)
        if cleaned_line.strip() or (line.strip() == "" and not in_html_comment):
            output.append(cleaned_line)
    return "\n".join(output).strip()


def _split_top_level_sections(text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current_heading: str | None = None
    active_fence: tuple[str, int] | None = None

    for line in normalize_newlines(text).split("\n"):
        next_fence = _fence_transition(line, active_fence)
        if next_fence != active_fence:
            active_fence = next_fence
            if current_heading is not None:
                sections[current_heading].append(line)
            continue
        if active_fence is None and line.startswith("## "):
            current_heading = line[3:].strip()
            sections.setdefault(current_heading, [])
            continue
        if current_heading is not None:
            sections[current_heading].append(line)

    return {heading: "\n".join(lines).strip() for heading, lines in sections.items()}


def extract_handoff_summary(tracking_text: str) -> tuple[list[str], str]:
    sections = _split_top_level_sections(tracking_text)

    unchecked: list[str] = []
    plan_clean = _strip_html_comments_outside_fences(sections.get("Plan", ""))
    active_fence: tuple[str, int] | None = None
    for line in plan_clean.split("\n"):
        next_fence = _fence_transition(line, active_fence)
        if next_fence != active_fence:
            active_fence = next_fence
            continue
        if active_fence is None:
            match = _UNCHECKED_ITEM_RE.match(line)
            if match:
                unchecked.append(match.group(1))

    rendered_blocks: list[str] = []
    for heading in HANDOFF_SECTIONS:
        raw_body = sections.get(heading, "")
        cleaned = _strip_html_comments_outside_fences(raw_body)
        body = cleaned if cleaned else "_None recorded._"
        rendered_blocks.append(f"## {heading}\n\n{body}")

    return unchecked, "\n\n".join(rendered_blocks)


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        cwd=cwd,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise WorkPackageError(f"Command failed ({' '.join(cmd)}): {detail}")
    return result


def _repo_root() -> Path:
    result = _run_cmd(["git", "rev-parse", "--show-toplevel"])
    if result.returncode != 0:
        raise WorkPackageError("Not inside a Git repository.")
    return Path(result.stdout.strip())


def _gh_authenticated(repo_root: Path) -> bool:
    if shutil.which("gh") is None:
        return False
    result = _run_cmd(["gh", "auth", "status"], cwd=repo_root)
    return result.returncode == 0


def _fetch_issue_with_gh(repo_root: Path, issue: int) -> dict | None:
    result = _run_cmd(
        ["gh", "issue", "view", str(issue), "--json", "title,body,comments"],
        cwd=repo_root,
    )
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _ref_exists(repo_root: Path, ref: str) -> bool:
    return _run_cmd(["git", "show-ref", "--verify", "--quiet", ref], cwd=repo_root).returncode == 0


def _remote_branch_exists(repo_root: Path, branch: str) -> bool:
    result = _run_cmd(
        ["git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}"],
        cwd=repo_root,
        check=True,
    )
    return bool(result.stdout.strip())


def _parse_positive_issue(value: str) -> int:
    if not value.isdigit() or int(value) <= 0:
        raise argparse.ArgumentTypeError("issue number must be a positive integer")
    return int(value)


def cmd_start(issue: int, title: str | None, base: str) -> int:
    repo_root = _repo_root()
    issue_url = f"{REPO_URL}/issues/{issue}"

    dirty = _run_cmd(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=repo_root,
        check=True,
    ).stdout.strip()
    if dirty:
        raise WorkPackageError(
            "You have uncommitted changes to tracked files. Commit or stash them before starting a new work package."
        )

    gh_ready = _gh_authenticated(repo_root)
    issue_data: dict | None = None
    if gh_ready:
        issue_data = _fetch_issue_with_gh(repo_root, issue)
        if issue_data is None and title is not None:
            print(
                f"Warning: could not read issue #{issue} with gh. Creating manual paste template.",
                file=sys.stderr,
            )

    if not title:
        if issue_data and isinstance(issue_data.get("title"), str) and issue_data["title"].strip():
            title = issue_data["title"].strip()
        elif gh_ready:
            raise WorkPackageError(
                f"Could not read issue #{issue} with gh. Pass the title as the second argument:\n"
                f'  python3 scripts/work_package.py start {issue} "<title from {issue_url}>"'
            )
        else:
            raise WorkPackageError(
                "Pass the issue title as the second argument:\n"
                f'  python3 scripts/work_package.py start {issue} "<title from {issue_url}>"'
            )

    branch = build_branch_name(issue, title)
    work_rel_path = Path(".work") / f"{branch}.md"
    work_file = repo_root / work_rel_path

    if _ref_exists(repo_root, f"refs/heads/{branch}"):
        raise WorkPackageError(
            f"Branch {branch} already exists locally. Check it out and read {work_rel_path.as_posix()} instead."
        )

    fetch = _run_cmd(["git", "fetch", "origin", base], cwd=repo_root)
    if fetch.returncode != 0:
        detail = fetch.stderr.strip() or f"exit code {fetch.returncode}"
        raise WorkPackageError(f"Could not fetch origin/{base}: {detail}")

    if _remote_branch_exists(repo_root, branch):
        raise WorkPackageError(
            f"Branch origin/{branch} already exists. Run `git fetch origin {branch} && git switch {branch}` and read {work_rel_path.as_posix()} instead."
        )

    template_probe = _run_cmd(
        ["git", "show", f"origin/{base}:{TEMPLATE_REL_PATH}"],
        cwd=repo_root,
    )
    if template_probe.returncode != 0:
        raise WorkPackageError(
            f"Template {TEMPLATE_REL_PATH} was not found on origin/{base}."
        )
    template_text = template_probe.stdout

    if work_file.exists():
        raise WorkPackageError(
            f"{work_rel_path.as_posix()} already exists on disk. Move or remove it before starting."
        )

    base_sha = _run_cmd(
        ["git", "rev-parse", "--short", f"origin/{base}"],
        cwd=repo_root,
        check=True,
    ).stdout.strip()

    description: str | None = None
    work_package_comment: str | None = None
    if issue_data is not None:
        raw_body = issue_data.get("body")
        description = raw_body if isinstance(raw_body, str) else ""
        raw_comments = issue_data.get("comments")
        if isinstance(raw_comments, list):
            work_package_comment = find_work_package_comment(raw_comments)

    ticket_section, ticket_status = build_ticket_section(
        issue_url, description, work_package_comment
    )
    if ticket_status == "description_only":
        print(
            f'Warning: could not find a "## Refactoring work package" comment on #{issue}. '
            "Issue description was copied; paste the work package comment by hand.",
            file=sys.stderr,
        )

    # --no-track so a later push goes to origin/<branch>, not to the base branch.
    _run_cmd(
        ["git", "switch", "--no-track", "-c", branch, f"origin/{base}"],
        cwd=repo_root,
        check=True,
    )

    rendered = render_tracking_file(
        template_text,
        issue=issue,
        title=title,
        issue_url=issue_url,
        branch=branch,
        base_ref=f"{base}@{base_sha}",
        ticket_section=ticket_section,
    )
    work_file.parent.mkdir(parents=True, exist_ok=True)
    with work_file.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(rendered)

    posix_work = work_rel_path.as_posix()
    print(f"Created branch {branch} and {posix_work} (uncommitted).")
    if ticket_status == "full":
        print("The Ticket section was filled from GitHub. Review it, then commit it:")
        print(f'  git add {posix_work} && git commit -s -m "chore: start work package #{issue}"')
    elif ticket_status == "description_only":
        print(f"Next: open {posix_work}, paste the work package comment from")
        print(f"  {issue_url}")
        print("into the Ticket section, then commit it:")
        print(f'  git add {posix_work} && git commit -s -m "chore: start work package #{issue}"')
    else:
        print(f"Next: open {posix_work} and paste the issue description and work package comment from")
        print(f"  {issue_url}")
        print("into the Ticket section, then commit it:")
        print(f'  git add {posix_work} && git commit -s -m "chore: start work package #{issue}"')
    print(f"Then start your agent and tell it to read {posix_work}.")
    return 0


def _tracked_work_files(repo_root: Path) -> list[str]:
    result = _run_cmd(["git", "ls-files", "-z", ".work"], cwd=repo_root, check=True)
    return [entry for entry in result.stdout.split("\0") if entry]


def _untracked_work_files(repo_root: Path) -> list[str]:
    result = _run_cmd(
        ["git", "ls-files", "-z", "--others", "--exclude-standard", ".work"],
        cwd=repo_root,
        check=True,
    )
    return [entry for entry in result.stdout.split("\0") if entry]


def cmd_finish(*, force: bool, dry_run: bool) -> int:
    repo_root = _repo_root()
    branch = _run_cmd(["git", "branch", "--show-current"], cwd=repo_root, check=True).stdout.strip()
    if not branch:
        raise WorkPackageError("Detached HEAD is not supported. Check out a feature branch first.")
    if branch in PROTECTED_BRANCHES:
        raise WorkPackageError(f"Refusing to run finish on mainline branch `{branch}`.")

    tracked_files = _tracked_work_files(repo_root)
    if not tracked_files:
        raise WorkPackageError(f"No tracked files found in .work/ on branch `{branch}`.")

    dirty_work = _run_cmd(
        ["git", "status", "--porcelain", "--untracked-files=no", "--", ".work"],
        cwd=repo_root,
        check=True,
    ).stdout.strip()
    if dirty_work:
        raise WorkPackageError(
            "Uncommitted changes found in .work/. Commit or review them before running finish so no notes are lost."
        )

    all_unchecked: list[tuple[str, str]] = []
    summaries: list[tuple[str, str]] = []
    for rel_path in tracked_files:
        file_path = repo_root / rel_path
        if not file_path.is_file() or file_path.suffix.lower() != ".md":
            continue
        text = file_path.read_text(encoding="utf-8", errors="replace")
        unchecked, summary = extract_handoff_summary(text)
        for item in unchecked:
            all_unchecked.append((rel_path, item))
        summaries.append((rel_path, summary))

    if all_unchecked:
        print("Warning: unchecked plan items remain:", file=sys.stderr)
        for rel_path, item in all_unchecked:
            print(f"  - [{rel_path}] {item}", file=sys.stderr)
        if not force and not dry_run:
            raise WorkPackageError("Finish aborted because unchecked plan items remain. Re-run with --force to proceed anyway.")

    untracked_files = _untracked_work_files(repo_root)
    if untracked_files:
        print(
            "Note: leaving untracked local files in .work/ untouched: "
            + ", ".join(untracked_files),
            file=sys.stderr,
        )

    print("Copy the summary below into your PR description:\n")
    print("<!-- BEGIN PR HANDOFF SUMMARY -->")
    for idx, (rel_path, summary) in enumerate(summaries):
        if len(summaries) > 1:
            if idx > 0:
                print()
            print(f"<!-- From {rel_path} -->")
        print(summary)
    print("<!-- END PR HANDOFF SUMMARY -->")

    if dry_run:
        print("\nDry run: no files were removed and no commit was created.")
        return 0

    before_sha = _run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, check=True).stdout.strip()
    issue_match = _ISSUE_FROM_BRANCH_RE.match(branch)
    commit_msg = (
        f"chore: remove work package tracking file (#{issue_match.group(1)})"
        if issue_match
        else "chore: remove work package tracking file"
    )

    _run_cmd(["git", "rm", "-q", "--", *tracked_files], cwd=repo_root, check=True)
    commit_res = _run_cmd(
        ["git", "commit", "-s", "-q", "-m", commit_msg, "--", *tracked_files],
        cwd=repo_root,
    )
    if commit_res.returncode != 0:
        # Restore removed files so the user does not lose them on a failed commit.
        _run_cmd(["git", "checkout", "HEAD", "--", *tracked_files], cwd=repo_root)
        detail = commit_res.stderr.strip() or commit_res.stdout.strip() or f"exit code {commit_res.returncode}"
        raise WorkPackageError(f"Could not commit removal of .work/ files: {detail}")

    after_sha = _run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, check=True).stdout.strip()
    print(
        f"\nRemoved {', '.join(tracked_files)} in commit {after_sha} "
        f"(previous copy remains in branch history at {before_sha})."
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="work_package.py",
        description="Start and finish ticket work packages tracked under .work/.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    start_parser = subparsers.add_parser(
        "start",
        help="Create a ticket branch from origin/<base> and an uncommitted .work/<branch>.md file.",
    )
    start_parser.add_argument("issue", type=_parse_positive_issue, help="GitHub issue number.")
    start_parser.add_argument(
        "title",
        nargs="?",
        default=None,
        help="Issue title (optional when gh is installed and authenticated).",
    )
    start_parser.add_argument(
        "--base",
        default=os.environ.get("BASE_BRANCH", "develop"),
        help="Base branch on origin to branch from (default: $BASE_BRANCH or develop).",
    )

    finish_parser = subparsers.add_parser(
        "finish",
        help="Print PR handoff sections from .work/, then remove .work/ in a signed-off commit.",
    )
    finish_parser.add_argument(
        "--force",
        action="store_true",
        help="Remove .work/ even if unchecked plan items remain.",
    )
    finish_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the extracted PR handoff summary without modifying git.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            return cmd_start(args.issue, args.title, args.base)
        if args.command == "finish":
            return cmd_finish(force=args.force, dry_run=args.dry_run)
        parser.error(f"Unknown command: {args.command}")
    except WorkPackageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
