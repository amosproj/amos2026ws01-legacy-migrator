<!--
Refactoring work package comment template.

Every refactoring ticket has two parts:
1. The issue description, written with the team's existing issue template in
   .github/ISSUE_TEMPLATE/ and following it exactly. Acceptance criteria and the
   Definition of Done go there.
2. One comment on that issue, written with this template. It holds the technical
   brief a coding agent needs to start: what must not change, which files the
   ticket owns, dependencies, how to validate and how risky it is.

Keep the first heading exactly as "## Refactoring work package" so developers,
agents and scripts/new-work-package.sh can find the comment. Fill in every
section and drop these HTML comments before posting.

Posting it:
- In the browser: open the issue, paste the filled text into the comment box
  and click "Comment".
- With the GitHub CLI (optional): gh issue comment <issue> --body-file <filled copy>

After posting, add the issue as a sub-issue of the refactoring parent issue and
set "blocked by" for every issue under "Depends on".
-->

## Refactoring work package

### Problem

<!-- What is wrong today, with one concrete example (file, function, symptom).
Example: `backend/chat/sources.py` and `backend/ingestion/lookup.py` both resolve a
SourceSpan to an excerpt, with different stale-commit handling. -->

### Behaviour to preserve

<!-- Observable behaviour that must not change, and every consumer of it: HTTP routes,
streamed events, CLI entry points in `backend/pyproject.toml`, Compose commands,
saved exports, frontend calls.
Example:
- `GET /api/sources/{id}` returns the same excerpt and commit-pinned link
- A stale commit still returns error code `stale_revision`
- Consumers: chat citation rendering, `ingest-export` CLI -->

### Scope

<!-- Files or directories this package owns. Packages that run in parallel must not
own the same files. Name what is explicitly out of scope.
Example:
Owns: `backend/chat/sources.py`, `backend/ingestion/lookup.py`, their tests
Out of scope: changing the SourceSpan contract, frontend changes -->

### Depends on

<!-- Issues that must be merged first, or "none". Also set them as "blocked by" in the
issue sidebar. Example: #150 (characterization tests for source lookup) -->

### Validation

<!-- Exact commands with their working directory, plus one check through a real caller
that shows behaviour is unchanged. Each acceptance criterion in the issue description
should be covered by at least one of these checks.
Example:
- `cd backend && uv run ruff check . && uv run ty check && uv run pytest`
- Characterization test `tests/api/test_sources.py::test_stale_commit` passes before and after
- Manual: ask the chat a question that cites a source; the link opens the pinned commit -->

### Risk

<!-- Keep one line. It decides how closely a human reviews the PR.
Low – internal change, well covered by tests
Medium – touches a shared module or weakly tested code
High – touches contracts, persistence, startup or many callers -->

### Review focus

<!-- Optional. Where a reviewer should look hardest.
Example: Removal of the compatibility path in `lookup.py`: check that no Compose
command still imports it. -->
