# #163 4 - Refactor: Organise test discovery and verify Catalog citations against Neo4j

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/163 · Branch: `163-4-refactor-organise-test-discovery-and-verify-cata` · Base: `develop@be7369f`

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
1. As a SunsetTracker developer,
2. I want to run both backend test suites from one directory and verify a Catalog answer against a disposable Neo4j database,
3. So that I can catch regressions in graph-backed citations from a clean checkout, including on a machine without access to the private reference repositories.

#### Acceptance criteria
* From `backend/`, `uv run --locked pytest -ra` discovers and runs both `tests/` and `code-ingestion-pipeline/tests/`. Each test is collected once. The summary shows why optional checks were skipped and which prerequisites enable them.
* One test guide lists the locations, working directories and commands for backend API tests, ingestion tests, frontend Vitest tests and SBOM tooling tests. It distinguishes the recorded-export integration check from fresh ingestion against a real reference checkout.
* One documented command starts or provisions an isolated Neo4j instance, waits for it to be ready, imports a committed `step-06` Catalog handoff through `persist_handoff`, exercises `POST /api/chat` and cleans up its own resources. It runs with Docker and the locked backend environment, without a private checkout, GitHub credentials or Ollama.
* The handoff uses generated records from one pinned Catalog run. Its snapshot identity, entities, relationships and source rows agree on the snapshot and repository revision wherever those fields apply. Record the input revision and how the fixture was obtained. The test works after PR #154 removes the full demo export.
* Asking “Where are the Product and Category endpoints implemented in the Catalog service?” returns the exported route declarations from `ProductResource.java:28` and `CategoryResource.java:17`. Both evidence links contain the Catalog commit and the correct lines. The test model provider receives the same two excerpts shown in the response.
* Changing the Catalog source revision in a temporary copy produces the streamed error `commit_sha_mismatch` before the model is called. The dedicated command exits unsuccessfully if the database is unavailable, the required test is skipped, or either API check fails.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153 with a completed `Refactoring work package` comment. Package 5 is marked as blocked by this issue because CI will call its integration command.
* A reviewed PR is merged into `develop`. It records the collection result for both suites, the exact integration command, both citations and the stale-revision result. Any `.work/` tracking file is removed before merge.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem
`backend/pyproject.toml` sets `testpaths = ["tests"]`. On `develop` at `c805e1d`, default collection from `backend/` found 74 tests. Explicitly including `code-ingestion-pipeline/tests/` found 218. The existing persisted-chat test also calls `ingest_step` and skips unless both `NEO4J_QUERY_TEST_URI` and `REFERENCE_SOURCE` are set.

#### Behaviour to preserve
Exercise the production handoff reader, Neo4j writer and reader, source resolver and chat route. Substitute only the model provider. Keep the existing opt-in fresh-ingestion test available for developers who have the reference checkout.

#### Scope
Own backend test discovery, the new database-backed test and its fixture, the local integration command and the test guide. A separate file such as `backend/tests/integration/test_catalog_handoff_chat.py` keeps this work independent of #156, which owns `backend/tests/test_graph_fragments.py` and the graph lookup refactor. Document how to run the frontend and launcher tests owned by #157 and #160. Package 5 owns CI wiring. #31 owns the product acceptance-question catalogue.

Start with `backend/tests/fixtures/catalog-service-step-06-{entities,sources}.jsonl`. They contain genuine Catalog data. Obtain the matching identity and relationships from the same generated run. Do not combine these entities with the five-component demo manifest. Keep the fixture under test ownership and use a temporary copy for the stale-revision case.

#### Depends on
None. Package 5 consumes the command delivered here. #148 is related through the removal of demo data.

#### Validation
* From `backend/`, run `uv run --locked pytest --collect-only -q` and `uv run --locked pytest -ra`. Check that both directories appear and optional skips have actionable reasons.
* Run the documented integration command twice with `REFERENCE_SOURCE` unset and Ollama stopped. Check both pinned links, the excerpts passed to the test provider and the `commit_sha_mismatch` event. Both runs must clean up their own database.
* Confirm that the dedicated command reports failure when its required database check cannot run. Record the final command on package 5 so CI can reuse it verbatim.

#### Risk
Medium. A mismatched fixture or an accidentally skipped database check can produce a misleading test result.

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
