# #161 Connect the Existing Comparison to the Frontend and Neo4j

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/161 · Branch: `161-connect-the-existing-comparison-to-the-frontend-an` · Base: `develop@65be2b8`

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
https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/161 below, then delete this comment. -->

### Issue description

#### User story
1. As a **migration manager**
2. I want / need **to compare previously analyzed migration stages directly through the application**
3. So that **I can identify architectural changes and track migration progress using persisted system knowledge and verifiable source evidence**

#### Acceptance criteria
* The existing stage comparison implementation from #131 and the existing frontend stage-selection inputs from #97 are reused; no duplicate comparison algorithm or stage-selection interface is introduced.
* The user can select an earlier and a later analyzed migration stage.
* A backend API accepts the selected stages and invokes the existing comparison functionality.
* The comparison retrieves the required persisted data from Neo4j and does not require local ingestion run-directory paths or temporary host-side artifacts.
* Required commit-pinned source information is retrieved through the agreed source retrieval approach.
* The backend returns structured comparison results and corresponding source evidence.
* Existing comparison statuses are preserved: Added, Removed, Modified, Moved, Moved_modified, and Unchanged.
* Component changes and supported file, symbol, relationship, and configuration changes are displayed.
* Existing deployment, database access, configuration, and code change categories are preserved where supported.
* The earlier and later stages are clearly identified in the frontend; mock results are replaced with actual backend results.
* Loading states and meaningful error messages are displayed. Missing, unavailable, or insufficient data is explicitly communicated, and unsupported architectural relationships are not presented as confirmed changes.
* The complete comparison workflow runs through the containerized application stack.
* Automated tests cover graph-backed comparison, API responses, frontend rendering, and error handling.
* An end-to-end test verifies the comparison of step-05 and step-06 using actual persisted reference-system data.
* The comparison workflow and its current limitations are documented.

#### Definition of done (DoD)
* Users can compare two previously analyzed migration stages through the existing frontend using Neo4j-backed comparison results and inspect the corresponding source evidence.

### Refactoring work package

None (feature ticket). Depends in practice on #159 for stage, component and file context in Neo4j.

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
