# #165 7 - Refactor: Document the repository layout and apply agreed path changes

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/165 · Branch: `165-7-refactor-document-the-repository-layout-and-appl` · Base: `develop@17c91c2`

<!--
Working state for the developer and coding agents on this ticket.
Created by `python3 scripts/work_package.py start`. Lives only on the feature branch.
Run `python3 scripts/work_package.py finish` before marking the PR ready for review
to print Decisions, Validation log and Noticed, out of scope for the PR description
and remove this file in a signed-off commit (CI warns on Draft PRs and blocks
ready-for-review PRs that still contain .work/).

Rules for agents:
- Read this file at the start of every session. "Ticket" holds a copy of the issue
  description and the work package comment, so you do not need GitHub access.
  Ask the developer whether the issue has changed since it was copied.
- Rewrite "Current state" after every completed step. Do not append to it.
- Append to "Decisions" and "Validation log". Never delete entries.
- Only tick a plan step after a matching Validation log entry exists.
- Put unrelated problems under "Noticed, out of scope" instead of fixing them.
-->

## Ticket

<!-- Paste the issue description and the "Refactoring work package" comment from
https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/165 below, then delete this comment. -->

### Issue description

### Refactoring work package

## Current state

Status: not started
Next step: read the ticket above, confirm the behaviour to preserve and write the plan below.
Blockers: none

## Plan

- [x] 1. Add a repository map section to the root README.md with real, linked paths
- [x] 2. Check that every linked path exists and the table renders

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->

- 2026-12-07 – README map only in this PR. The proposed move backend/code-ingestion-pipeline/tester_ingest.py → scripts/tester/ingest.py is not applied until its owners confirm on #165.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->

- 2026-12-07 – Repository root, `for p in <18 linked paths>; do [ -e "$p" ] && echo OK || echo MISSING; done` – all 18 paths OK. Checked the table in the VS Code Markdown preview: 9 rows render, links open.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
