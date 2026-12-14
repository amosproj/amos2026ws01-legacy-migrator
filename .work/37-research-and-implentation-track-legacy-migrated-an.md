# #37 Research and Implentation: Track Legacy, Migrated, and Replaced Components

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/37 · Branch: `37-research-and-implentation-track-legacy-migrated-an` · Base: `develop@65be2b8`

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

#### User story
1. As a **project manager or architect**
2. I want / need **to see which parts still belong to the legacy system, which have already been migrated, and which legacy parts have been replaced**
3. So that **I can understand the current migration status of the system**

#### Acceptance criteria
* The system can distinguish between relevant legacy and migrated components.
* Components that have already been replaced can be identified.
* The migration status is derived from available project evidence rather than manually entered assumptions.
* The status can be queried for the selected reference-system stage.
* At least the step-05 and step-06 states can be represented.
* The information can be consumed by the backend/query layer.
* The result is understandable without requiring the user to inspect the underlying graph directly.

#### Definition of done (DoD)
* The prototype can provide an evidence-based overview of legacy, migrated, and replaced components for the initial reference-system scenario.

#### DoD general criteria
* Feature has been fully implemented.
* Feature has been merged into the mainline.
* All acceptance criteria were met.
* Product owner approved features.
* All tests are passing.
* Developers agreed to release.

<!-- Paste the "Refactoring work package" comment from
https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/37 below, then delete this comment. -->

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
