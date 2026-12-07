# #156 1- Refactor: Simplify the backend graph-to-source lookup

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/156 · Branch: `156-1-refactor-simplify-the-backend-graph-to-source-lo` · Base: `develop@17c91c2`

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
1. As a SunsetTracker backend developer,
2. I want / need snapshot access, symbol selection, and source resolution in `backend/app/graph_fragments.py` separated into focused functions and unused parallel-development compatibility code removed,
3. So that the graph-to-source lookup is easy to understand, unit-test without Neo4j, and maintain without risking regressions in pinned source citations.

#### Acceptance criteria
* `backend/app/graph_fragments.py` separates snapshot access (stage-revision verification, Catalog symbol loading through an injectable entity-loader callable defaulting to `migration_assistant.api.load_snapshot`, and Neo4j/empty-snapshot error handling), pure symbol selection, and source resolution (keeping `fragment_positions`) into focused functions rather than handling all stages in one function.
* Parallel-development compatibility code that callers no longer need is removed:
  * Dynamic `import_module` calls, private runtime-checkable `Protocol`s, `_SnapshotEntity`, `GRAPH_INSTALL_MESSAGE`, and the `graph_integration_unavailable` path in `backend/app/graph_fragments.py` are replaced with direct imports.
  * `_LegacyLoadResult` and the non-JSONL export branch in `backend/app/source_loader_adapter.py` (along with `test_api_accepts_legacy_loader_export` in `backend/tests/test_source_fragments.py`) are removed.
  * The `conversation_id`-as-`step_id` fallback (`legacy_step`) in `backend/app/main.py` is removed while keeping `conversation_id` as an optional field on `ChatRequest`.
  * The leftover `import_module("migration_assistant.api")` in `backend/tests/test_symbol_query.py` is replaced with a direct import.
* Asking the `step-06` Catalog question ("Where are the Product and Category endpoints implemented in the Catalog service?") via `POST /api/chat` still returns the same two excerpts (`@Path("/CustomerOrderServicesWeb/jaxrs/Product")` at `ProductResource.java:28` and `@Path("/CustomerOrderServicesWeb/jaxrs/Category")` at `CategoryResource.java:17`), commit-pinned GitHub links, and model evidence payload.
* A stale revision between the graph snapshot and the source export (or a stale `SourceSpan` commit SHA) still produces `commit_sha_mismatch`; missing stage (`stage_not_loaded`), missing Catalog symbols (`catalog_not_loaded`), Neo4j lookup failure (`graph_lookup_failed`), and unmatched questions (`no_source_hits`) still return their structured error codes.
* Always-run tests in `backend/tests/test_graph_fragments.py` replace `test_chat_explains_when_graph_integration_is_unavailable` and cover snapshot access, symbol selection, source resolution, the `step-06` Catalog question, named-symbol matching, and the active lookup error paths (including `commit_sha_mismatch`) against the committed `tests/fixtures/` files without requiring Neo4j or `REFERENCE_SOURCE`, while keeping the existing opt-in Neo4j test (`test_chat_uses_the_persisted_catalog_fragments`) intact.
* All backend CI checks (Ruff lint and format, `ty`, query API tests, ingestion pipeline tests, bytecode compilation, and `/api/health` startup check) pass.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153 with one completed `## Refactoring work package` comment covering scope, behaviour to preserve, dependencies, and repeatable validation.
* Reviewed PR merged into `develop` recording the validation commands, inputs, and observed results (including real Neo4j evidence for the `step-06` Catalog question and `commit_sha_mismatch`), with any `.work/` tracking file removed before merge.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem

`backend/app/graph_fragments.py:resolve_question_fragments` currently mixes four responsibilities in one function: dynamic `import_module` calls and four private runtime-checkable `Protocol`s introduced in PR #135 while #94, #67, and #96 were in flight; stage-revision verification and Neo4j snapshot loading via `migration_assistant.api.load_snapshot`; keyword/route symbol matching; and source-fragment resolution. Because snapshot reading is wired directly inside the function, `backend/tests/test_graph_fragments.py` has no always-run unit test covering `resolve_question_fragments`—only a missing-import mock runs by default, while the persisted Catalog chat test skips unless `NEO4J_QUERY_TEST_URI` and `REFERENCE_SOURCE` are set.

Three small parallel-development compatibility paths also remain in neighbouring files even though callers no longer need them: `_LegacyLoadResult` (pre-JSONL export support) in `backend/app/source_loader_adapter.py`, the `conversation_id`-as-`step_id` fallback (`legacy_step`) in `backend/app/main.py`, and `import_module("migration_assistant.api")` in `backend/tests/test_symbol_query.py`.

#### Behaviour to preserve

* `POST /api/chat` with `GRAPH_RUN_DIR` configured, `step_id: "step-06"`, and `"Where are the Product and Category endpoints implemented in the Catalog service?"` still streams `sources`, `evidence`, and answer deltas with:
  * `ProductResource.java` line 28 (`@Path("/CustomerOrderServicesWeb/jaxrs/Product")`) and `CategoryResource.java` line 17 (`@Path("/CustomerOrderServicesWeb/jaxrs/Category")`),
  * commit-pinned GitHub URLs at `474422cf156eb9bcce4267578b089a15edcc3733`,
  * the same evidence payload passed to `QueryService.stream_answer`.
* `POST /api/chat` still matches named non-file Catalog symbols for non-route questions, falls back to LLM-only chat when `GRAPH_RUN_DIR` is unset, and still accepts optional `conversation_id` on `ChatRequest` (without reading a stage from it).
* Active structured error codes on `POST /api/chat` remain unchanged: `invalid_graph_run`, `stage_not_loaded`, `commit_sha_mismatch`, `graph_lookup_failed`, `catalog_not_loaded`, and `no_source_hits`. Only the obsolete `graph_integration_unavailable` path is removed.
* `POST /api/source-fragment` with JSONL `SOURCE_LOAD_RESULT` or `GRAPH_RUN_DIR` still returns the same `SourceFragment` payload and HTTP 404 error codes (`fetcher_unavailable`, `path_not_loaded`, `commit_sha_mismatch`, `line_range_out_of_bounds`).
* `fragment_positions` in `backend/app/graph_fragments.py` preserves symbol ordering, stage attachment, and optional column bounds.
* Consumers: frontend chat (`frontend/src/services/api.ts`), `POST /api/chat`, `POST /api/source-fragment`, `docker-compose.graph.yml`, `docker-compose.tester.yml`, `run-tester.sh` / `run-tester.ps1`.

#### Scope

* **Owns:** `backend/app/graph_fragments.py`, `backend/app/source_loader_adapter.py`, `backend/app/main.py` (chat `step_id` handling and `resolve_question_fragments` call site only), `backend/tests/test_graph_fragments.py`, `backend/tests/test_source_fragments.py`, and the two-line `import_module` cleanup in `backend/tests/test_symbol_query.py` (keep changes to `test_symbol_query.py` limited to replacing `import_module("migration_assistant.api")` with a direct import so package 4 owns the rest of that test file).
* **Design boundary:** Keep the lookup as focused functions inside `backend/app/graph_fragments.py`—snapshot access (with an injectable `load_entities` callable defaulting to `migration_assistant.api.load_snapshot`), pure symbol selection, and source resolution (keeping `fragment_positions`). Do not add new modules or wrapper classes.
* **Out of scope:** `backend/code-ingestion-pipeline/` (`migration_assistant.api.load_snapshot` and Neo4j query implementation), `backend/shared_contracts/`, `backend/app/source_fragments.py`, `backend/app/symbol_query.py`, `backend/app/schemas.py` (`ChatRequest.conversation_id` remains optional), frontend changes, CI workflows, and the reproducible Neo4j integration test harness (owned by package 4).

#### Depends on

none (direct sub-issue of #153; can be implemented independently of the other refactoring work packages).

#### Validation

1. **Backend lint, type-check, and unit suites (from `backend/`):**

```bash
cd backend
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest tests -v
uv run --directory code-ingestion-pipeline --project .. pytest tests -v
uv run python -m compileall -q app shared_contracts code-ingestion-pipeline/src
uv run python -c "
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    r = client.get('/api/health')
    assert r.status_code == 200, r.text
"
```

2. **Always-run lookup tests without Neo4j (from `backend/`):**
   * Confirm the new fixture-backed tests in `tests/test_graph_fragments.py` run and pass by default (not skipped), covering the separated lookup stages, the `step-06` Catalog route question (`ProductResource.java:28` and `CategoryResource.java:17`), named-symbol lookup, `stage_not_loaded`, `commit_sha_mismatch`, `catalog_not_loaded`, `graph_lookup_failed`, and `no_source_hits`.
   * Confirm `tests/test_source_fragments.py` and `tests/test_api.py` pass after removing `_LegacyLoadResult` and `legacy_step`.
   * Confirm no references remain in `backend/app/` or `backend/tests/` to `graph_integration_unavailable`, `_LegacyLoadResult`, or `legacy_step`.

3. **Real-caller check with Neo4j using the committed `step-06-full` export (no private `REFERENCE_SOURCE` required):**

```bash
# Terminal 1 — from repo root: start Neo4j
docker compose up -d neo4j

# Import the committed step-06 snapshot into Neo4j
cd backend/code-ingestion-pipeline
uv run --project .. persist-handoff --handoff-dir demo-data/step-06-full

# Start the backend pointing at that run (mock LLM is sufficient to inspect the evidence stream)
cd ..
GRAPH_RUN_DIR=code-ingestion-pipeline/demo-data/step-06-full uv run uvicorn app.main:app
```

```bash
# Terminal 2 — verify the Catalog route question returns both pinned excerpts
curl -fsS -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"query": "Where are the Product and Category endpoints implemented in the Catalog service?", "step_id": "step-06"}'
```

   * Verify the `evidence` NDJSON event contains `ProductResource.java` line 28 (`@Path("/CustomerOrderServicesWeb/jaxrs/Product")`) and `CategoryResource.java` line 17 (`@Path("/CustomerOrderServicesWeb/jaxrs/Category")`) with GitHub URLs pinned to `474422cf156eb9bcce4267578b089a15edcc3733`.
   * Repeat with a temporary `GRAPH_RUN_DIR` containing `demo-data/step-06-full/snapshot-identity.json` and a copy of `sources.jsonl` whose `legacy-example-catalog-service` `commitSha` is replaced with `"0" * 40`; verify `POST /api/chat` emits an `error` event with `"code": "commit_sha_mismatch"`.
   * Optional (if a local `REFERENCE_SOURCE` checkout is available): from `backend/`, also run `REFERENCE_SOURCE=/path/to/legacy-example-stages NEO4J_QUERY_TEST_URI=bolt://127.0.0.1:7687 uv run --locked pytest tests/test_graph_fragments.py -k persisted_catalog -q`.

#### Risk

Medium – touches the shared chat and source-fragment lookup path (`main.py`, `graph_fragments.py`, `source_loader_adapter.py`), where `resolve_question_fragments` currently lacks always-run unit coverage.

#### Review focus

* Check that `graph_fragments.py` separates snapshot access, symbol selection, and source resolution cleanly without introducing unnecessary classes/modules or touching `migration_assistant.api`.
* Verify that none of the removed compatibility paths (`import_module` / `graph_integration_unavailable`, `_LegacyLoadResult`, `legacy_step`) still have runtime, Compose, or frontend callers.
* Check that `commit_sha_mismatch` is still raised both when snapshot revisions disagree with the stage export and when `LoaderFragmentFetcher.fetch` sees a stale `SourceSpan`.
* Verify that the new tests in `test_graph_fragments.py` run without Neo4j and that the PR records observed outputs from the real Neo4j check.

## Current state

Status: complete
Next step: run `python3 scripts/work_package.py finish`, push `156-1-refactor-simplify-the-backend-graph-to-source-lo`, and open a PR into `develop`.
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Verify baseline backend checks pass before edits
- [x] 2. Refactor `backend/app/graph_fragments.py` into focused snapshot access, symbol selection, and source resolution functions with direct imports
- [x] 3. Remove `_LegacyLoadResult` from `backend/app/source_loader_adapter.py` (and its test in `test_source_fragments.py`), `legacy_step` fallback from `backend/app/main.py`, and `import_module` from `backend/tests/test_symbol_query.py`
- [x] 4. Replace `test_chat_explains_when_graph_integration_is_unavailable` in `backend/tests/test_graph_fragments.py` with always-run fixture-backed tests covering all lookup stages and error paths
- [x] 5. Run all backend CI checks (ruff, ty, pytest, ingestion pytest, compileall, `/api/health`) and verify no removed compatibility symbols remain
- [x] 6. Run real-caller Neo4j validation with `step-06` handoff (`POST /api/chat` evidence and `commit_sha_mismatch`)

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-07 – Resolve `migration_assistant.api.load_snapshot` at call time via `_default_load_entities` when `load_entities=None` instead of binding `load_entities=load_snapshot` in the function signature – Binding at `def` time breaks `monkeypatch.setattr(ingestion_api, "load_snapshot", ...)` in `tests/test_acceptance_baseline.py` and in tests that patch `migration_assistant.api`.
- 2026-12-07 – Type `fetcher` as `LoaderFragmentFetcher` on `load_catalog_symbols` and `resolve_question_fragments` (while keeping `FragmentFetcher` on `resolve_symbol_fragments`) – Removing the private `_StageFragmentFetcher` protocol leaves `LoaderFragmentFetcher` as the concrete stage-aware fetcher used by `main.py`, while `resolve_symbol_fragments` only needs `FragmentFetcher`.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-07 – `backend/` – `uv sync --locked && uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest tests/test_graph_fragments.py tests/test_source_fragments.py tests/test_api.py -v` – passed (37 passed, 1 skipped: `test_chat_uses_the_persisted_catalog_fragments` requires `NEO4J_QUERY_TEST_URI` and `REFERENCE_SOURCE`) – baseline before edits.
- 2026-12-07 – `backend/` – `uv run ruff check . && uv run ruff format --check . && uv run ty check` – passed (`All checks passed!`, `84 files already formatted`, `All checks passed!`).
- 2026-12-07 – `backend/` – `uv run pytest tests -v` – 135 passed, 14 skipped in 0.91s (skipped checks require Neo4j / `REFERENCE_SOURCE` / live LLM; `test_graph_fragments.py` ran 11 always-run tests against `tests/fixtures/catalog-step-06-handoff` with `MockLlmProvider` and monkeypatched `migration_assistant.api.load_snapshot`, plus 1 skipped Neo4j test).
- 2026-12-07 – `backend/` – `uv run --directory code-ingestion-pipeline --project .. pytest tests -v` – 145 passed, 16 skipped, 4 warnings in 30.82s.
- 2026-12-07 – `backend/` – `uv run python -m compileall -q app shared_contracts code-ingestion-pipeline/src` – passed (exit 0).
- 2026-12-07 – `backend/` – `uv run python -c "from fastapi.testclient import TestClient; from app.main import app; ... r = client.get('/api/health'); assert r.status_code == 200"` – passed (`{'status': 'ok', 'service': 'sunsettracker-backend', 'version': '0.2.0', 'model': 'mock'}`).
- 2026-12-07 – `backend/` – `! rg -n "graph_integration_unavailable|_LegacyLoadResult|legacy_step" app tests` – passed (exit 0, no references remain).
- 2026-12-07 – `backend/` – `NEO4J_QUERY_TEST_URI=bolt://127.0.0.1:7687 uv run --locked pytest tests/integration/test_catalog_handoff_chat.py -v` – 3 passed in 4.75s (live Neo4j container via Colima).
- 2026-12-07 – `backend/` – `uv run --directory code-ingestion-pipeline --project .. persist-handoff --handoff-dir ../tests/fixtures/catalog-step-06-handoff` + `GRAPH_RUN_DIR=tests/fixtures/catalog-step-06-handoff uv run uvicorn app.main:app` + `POST /api/chat` – persisted 72 entities / 136 relationships (`78984897aa3f7ccac2228072e4b784c503061570f6c68c23c6ebde827cce8b38`); `evidence` returned `CategoryResource.java` L17-L49 (`@Path("/CustomerOrderServicesWeb/jaxrs/Category")`) and `ProductResource.java` L28-L100 (`@Path("/CustomerOrderServicesWeb/jaxrs/Product")`) pinned to `474422cf156eb9bcce4267578b089a15edcc3733` (Mock LLM); stale `sources.jsonl` (`commitSha` = `"0" * 40`) returned `{"type": "error", "code": "commit_sha_mismatch"}`.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- The issue's Neo4j validation snippet references `backend/code-ingestion-pipeline/demo-data/step-06-full`, which was replaced on `develop` by `backend/tests/fixtures/catalog-step-06-handoff`.
