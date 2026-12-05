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

Status: ready for review
Next step: run `python3 scripts/work_package.py finish` when preparing the PR for review.
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Unify backend pytest discovery and skip diagnostics: update `backend/pyproject.toml` `testpaths = ["tests", "code-ingestion-pipeline/tests"]`, fix cwd-relative config path in `backend/code-ingestion-pipeline/tests/test_configuration.py`, and make `backend/tests/test_stage_compare.py` skip reason name its prerequisite. Verify with `uv run --locked pytest --collect-only -q` and `uv run --locked pytest -ra` from `backend/`.
- [x] 2. Generate and commit the pinned Catalog `step-06` handoff fixture under `backend/tests/fixtures/catalog-step-06-handoff/` (`snapshot-identity.json`, `entities.jsonl`, `relationships.jsonl`, `sources.jsonl`, and `README.md` recording commit `474422cf156eb9bcce4267578b089a15edcc3733` and generation method) using the current `develop` pipeline (`GraphifyAdapter` + `write_relationship_handoff`) on the pinned 10 Catalog source files, leaving existing `catalog-service-step-06-{entities,sources}.jsonl` untouched for #156/#31.
- [x] 3. Add `backend/tests/integration/test_catalog_handoff_chat.py` covering: (a) an always-on fixture consistency check via `read_relationship_handoff` (zero issues, matching snapshot ID and commit SHA across all files), and (b) `NEO4J_QUERY_TEST_URI`-gated Neo4j integration checks importing the fixture via `persist_handoff`, querying `POST /api/chat` for `ProductResource.java:28` (`L28-L100`) and `CategoryResource.java:17` (`L17-L49`) with exact excerpt verification against the test model provider, and checking `commit_sha_mismatch` before any model call on a temporary modified copy (with Neo4j snapshot cleanup).
- [x] 4. Add the zero-flag cross-platform runner `backend/scripts/verify_catalog_neo4j.py` (invoked from `backend/` as `uv run --locked python scripts/verify_catalog_neo4j.py`) plus unit tests in `backend/tests/test_verify_catalog_neo4j.py` covering Docker startup failure, Neo4j readiness failure, skipped-test enforcement via JUnit XML, and cleanup of only the container it created.
- [x] 5. Create `Documentation/development/testing.md` as the single canonical test guide (backend API, ingestion, recorded-export Neo4j integration vs fresh-ingestion checks, frontend Vitest, SBOM tooling, and work-package tooling tests; noting launcher test ownership under #160), and link to it from `README.md`, `backend/README.md`, `backend/code-ingestion-pipeline/README.md`, and `frontend/README.md` while trimming duplicated test blocks.
- [x] 6. Run full validation: `ruff check .`, `ruff format --check .`, `ty check`, `uv run --locked pytest --collect-only -q`, `uv run --locked pytest -ra` from `backend/`; run `uv run --locked python scripts/verify_catalog_neo4j.py` twice with `REFERENCE_SOURCE` unset and Ollama stopped (verifying both citations, excerpts, `commit_sha_mismatch`, and container cleanup); verify failure exit when Docker/Neo4j is unavailable; and verify frontend and SBOM test commands documented in the guide.

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-03 – Confirmed via `gh issue view 163 --comments` that issue #163 and its work package comment match `.work/163-4-refactor-organise-test-discovery-and-verify-cata.md` unchanged.
- 2026-12-03 – Generate a fresh 4-file Catalog `step-06` handoff fixture under `backend/tests/fixtures/catalog-step-06-handoff/` using the current `develop` pipeline (including PR #169 `declarationRanges`: `CategoryResource` L17–L49, `ProductResource` L28–L100) from the 10 pinned files in `catalog-service-step-06-sources.jsonl` (commit `474422cf156eb9bcce4267578b089a15edcc3733`), leaving existing `catalog-service-step-06-{entities,sources}.jsonl` untouched. Why: matches live `ingest` and `test_chat_uses_the_persisted_catalog_fragments`, while avoiding conflicts with #156 (`test_graph_fragments.py`) and #31 (`test_acceptance_baseline.py`). Rejected reusing pre-#169 single-line spans verbatim.
- 2026-12-03 – Implement the dedicated integration command as a zero-flag cross-platform Python runner at `backend/scripts/verify_catalog_neo4j.py`, invoked from `backend/` as `uv run --locked python scripts/verify_catalog_neo4j.py`. Why: runs identically on Linux CI (Package 5), macOS, and Windows PowerShell, stays under `backend/` for Ruff formatting/linting and CI path triggers, avoids exposing a test runner in `[project.scripts]`, and keeps the CLI minimal per project conventions. Rejected repo-root `scripts/`, Bash-only script, and optional `--neo4j-uri` flags.
- 2026-12-03 – Gate Neo4j tests in `backend/tests/integration/test_catalog_handoff_chat.py` on `NEO4J_QUERY_TEST_URI` alone (no `REFERENCE_SOURCE` required), with JUnit XML verification in `verify_catalog_neo4j.py` so any skip or 0-test run exits non-zero. Why: reuses the existing query-API Neo4j env var (`neo4j/change-this` auth) consistently with `test_graph_fragments.py` and `test_symbol_query.py`. Rejected adding a separate env var name or custom pytest CLI flag.
- 2026-12-03 – Create `Documentation/development/testing.md` as the single maintained test guide and link to it from `README.md`, `backend/README.md`, `backend/code-ingestion-pipeline/README.md`, and `frontend/README.md`. Why: `Documentation/build-documentation/` is the frozen Sprint 6 PDF deliverable source (`render_pdf.py` -> `Deliverables/sprint-06/build-documentation.pdf`) and should not drift from the submitted deliverable. Rejected editing `Documentation/build-documentation/Automated-tests.md` in place or adding a root `TESTING.md`.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-03 – `backend/`: `uv run --locked --no-sync pytest --collect-only -q` – 280 tests collected (280 unique node IDs across `tests/` and `code-ingestion-pipeline/tests/`).
- 2026-12-03 – `backend/`: `uv run --locked --no-sync pytest -ra` – 252 passed, 28 skipped, 0 failed; all skipped tests list actionable prerequisite env vars or `.cache/compare` ingest commands (`--no-sync` used in sandbox; full `uv run --locked` run in Step 6).
- 2026-12-03 – `backend/code-ingestion-pipeline/`: `uv run --locked --no-sync --project .. pytest tests -q` – 145 passed, 16 skipped.
- 2026-12-03 – `backend/`: generated `tests/fixtures/catalog-step-06-handoff/` from the 10 pinned files in `catalog-service-step-06-sources.jsonl` (commit `474422cf156eb9bcce4267578b089a15edcc3733`) via `GraphifyAdapter` + `write_relationship_handoff(..., graph_mode="per-component")`; `read_relationship_handoff` verified `snapshotId=78984897aa3f7ccac2228072e4b784c503061570f6c68c23c6ebde827cce8b38`, 72 entities, 136 relationships, 0 issues, `CategoryResource` `L17-L49`, `ProductResource` `L28-L100`.
- 2026-12-03 – `backend/`: `uv run --locked --no-sync pytest tests/integration/test_catalog_handoff_chat.py -ra` – 1 passed (fixture consistency), 2 skipped (Neo4j tests gated on `NEO4J_QUERY_TEST_URI`, live-tested in Step 6); `ruff check .`, `ruff format --check .`, and `ty check` all passed.
- 2026-12-03 – `backend/`: `uv run --locked --no-sync pytest tests/test_verify_catalog_neo4j.py -v` – 14 passed (watched RED fail with `ModuleNotFoundError` before implementing `scripts/verify_catalog_neo4j.py`); `ruff check .`, `ruff format --check .`, and `ty check` all passed.
- 2026-12-03 – repo root: verified all relative markdown links in `Documentation/development/testing.md`, `README.md`, `backend/README.md`, `backend/code-ingestion-pipeline/README.md`, and `frontend/README.md` resolve to existing files (except pre-existing `scripts/sbom/manual-components.json` in `README.md`).
- 2026-12-03 – `backend/`: `uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked ty check` – passed (84 files formatted, 0 lint/type errors).
- 2026-12-03 – `backend/`: `uv run --locked pytest --collect-only -q` – 297 tests collected across `tests/` and `code-ingestion-pipeline/tests/`, 297 unique node IDs.
- 2026-12-03 – `backend/`: `uv run --locked pytest -ra` – 267 passed, 30 skipped, 0 failed; all skipped tests display actionable prerequisites.
- 2026-12-03 – `backend/code-ingestion-pipeline/`: `uv run --locked --project .. pytest tests -q` – 145 passed, 16 skipped.
- 2026-12-03 – `backend/`: `env -u REFERENCE_SOURCE uv run --locked python scripts/verify_catalog_neo4j.py` (run 1 & run 2, Docker 29.9.3, Ollama stopped, `MockLlmProvider` substituted) – both exited 0 (`3 passed in 2.42s` and `3 passed in 2.67s`, 0 skips); `docker ps -a --filter name=sunsettracker-catalog-verify-` showed 0 leftover containers after each run.
- 2026-12-03 – `backend/`: `DOCKER_HOST=unix:///nonexistent.sock uv run --locked python scripts/verify_catalog_neo4j.py` – exited 1 with actionable Docker connection error.
- 2026-12-03 – repo root: `python3 -m unittest discover -s scripts/sbom -p 'test_*.py'` (2 passed) and `python3 -m unittest discover -s scripts -p 'test_*.py'` (25 passed).
- 2026-12-03 – `frontend/`: `npm run lint && npm run typecheck && npm test` (12 files, 46 passed) and `npm run build` (exited 0).
- 2026-12-05 – `backend/` (post code-review fixes): `uv run --locked --no-sync ruff check . && uv run --locked --no-sync ruff format --check . && uv run --locked --no-sync ty check` (0 errors, 84 files formatted); `uv run --locked --no-sync pytest -ra` (275 passed, 30 skipped, 0 failed; 305 collected); `uv run --locked --no-sync python scripts/verify_catalog_neo4j.py` (live Docker Neo4j, exited 0, 3 passed in 2.17s, 0 skips).

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- Pre-existing broken link in `README.md`: `scripts/sbom/manual-components.json` does not exist on disk.
