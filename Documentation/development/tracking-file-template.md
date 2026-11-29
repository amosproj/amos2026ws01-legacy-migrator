# #{{ISSUE}} {{TITLE}}

Issue: {{ISSUE_URL}} · Branch: `{{BRANCH}}` · Base: `{{BASE}}`

<!--
Working state for the developer and coding agents on this ticket.
Created by scripts/new-work-package.sh. Lives only on the feature branch.
Move decisions and validation evidence into the PR description, then delete
this file in the last commit before merging (CI blocks PRs that still contain .work/).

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

{{TICKET}}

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
