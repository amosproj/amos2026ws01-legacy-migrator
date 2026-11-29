<!--
Refactoring work package issue template.

Use this as the issue body for one reviewable refactoring step. Fill in every
section so a coding agent can start from the issue alone, then delete these
comments. Follow the refactoring and validation guidance in
Documentation/development/agent-instructions.md.

Create the issue with a title starting "refactor: " and the refactoring label:
  gh issue create --title "refactor: …" --label refactoring --body-file <filled copy>
or paste the filled copy into a blank issue.

After creating it, add the issue as a sub-issue of the refactoring parent issue
and set "blocked by" for every issue under "Depends on".
-->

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
that shows behaviour is unchanged.
Example:
- `cd backend && uv run ruff check . && uv run ty check && uv run pytest`
- Characterization test `tests/api/test_sources.py::test_stale_commit` passes before and after
- Manual: ask the chat a question that cites a source; the link opens the pinned commit -->

### Done when

<!-- Checkable criteria a reviewer can tick. Example:
- [ ] One implementation of source lookup remains and both callers use it
- [ ] All validation steps above pass and are recorded in the PR
- [ ] No change to API responses or CLI output -->

### Risk

<!-- Keep one line. It decides how closely a human reviews the PR.
Low – internal change, well covered by tests
Medium – touches a shared module or weakly tested code
High – touches contracts, persistence, startup or many callers -->

### Review focus

<!-- Optional. Where a reviewer should look hardest.
Example: Removal of the compatibility path in `lookup.py`: check that no Compose
command still imports it. -->
