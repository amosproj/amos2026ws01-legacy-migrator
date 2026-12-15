# #161 Neo4j source for the stage comparison

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/161 · Branch: `161-neo4j-source-for-the-stage-comparison` · Base: `develop@2c8a7e1`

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



### Issue description

Scope of this work package (second PR, "Closes #161"):
PR #194 (merged) already delivered POST /api/comparison, Docker setup and the Stage Comparison tab, reading saved runs via backend/app/comparison_source.py load_stage_for().
Now that #196 (#159) is merged, switch load_stage_for() to read the stage from Neo4j:
Stage(step_id) -[:SELECTS_SNAPSHOT]-> Snapshot, then load that snapshot's entities, relationships and file hashes, and build the same StageData so compare_stage_data(), the API and the frontend stay unchanged.
Add tests and one end-to-end test on persisted step-05 → step-06 data (expected: 5 components, 298 symbols, 296 relationships, catalog-service added).

### Refactoring work package

## Current state

Status: not started
Next step: read the ticket above, confirm the behaviour to preserve and write the plan below.
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [ ] 1. Reproduce the behaviour to preserve through one real caller (add a characterization test if coverage is missing)
- [ ] 2. …

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
