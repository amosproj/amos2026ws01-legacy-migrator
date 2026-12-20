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

Status: all plan steps (1–9) done and validated (1–7 committed by developer, last 077281d; step 8 uncommitted)
Next step: developer commits step 8 and pushes; then `python3 scripts/work_package.py finish` before marking the PR ready (prints the handoff summary and removes this file).
Blockers: none. Which CI checks failed on PR #202 is still unknown (no `gh`); every job that could be reproduced locally is green.

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
Behaviour to preserve: `load_stage(run_dir)` on the cached step-05/step-06 runs gives
step-05 = 4 components, 135 files, 669 symbols, 1685 relationships, 0 unmapped;
step-06 = 5 / 143 / 750 / 1890 / 0; the comparison is `ready` with catalog-service `added`
(checked 2026-12-15 on `.cache/compare/step-05/20261128T122354Z-4ub8fsl1` and
`step-06/20261128T122545Z-4ut4mwtx`).

Mapping Neo4j -> StageData (one snapshot per stage):

| StageData field | Saved run source | Neo4j source |
|---|---|---|
| stage | `sources.jsonl` `stage` | `Stage.step_id` |
| snapshot_id | `snapshot-identity.json` | `Snapshot.snapshot_id` selected by `(:Stage {step_id})-[:SELECTS_SNAPSHOT]->` |
| members | `sourceMembers` | `Snapshot.snapshot_identity_json` -> `SnapshotIdentity.source_members` |
| files (commit, contentSha256) | `sources.jsonl` | `File` nodes with this `snapshot_id`, skipping `extraction_status = observed_only` (those are not in `sources.jsonl`) |
| symbols + evidence | `entities.jsonl` | `load_entities()` -> `fact.to_record_dict()` (rebuilds `evidenceReferences` from the source span, as ingestion does) |
| relationships + evidence | `relationships.jsonl` | `load_relationships()` -> `fact.to_record_dict()` |
| unmapped_relationships | relationships with an endpoint not in entities | always 0: Neo4j refuses edges without both endpoints |
| run_dir | run folder | not stored; set to a neutral label `neo4j:<stage>` (hidden in the API anyway) |

Steps:
- [x] 1. Characterization: add a test that pins the numbers above for `load_stage()` on a small fixture (existing fixtures in `tests/`) so the refactor in step 2 cannot change behaviour. Run ruff, ty, pytest.
- [x] 2. Refactor `stage_compare.py` without behaviour change: split `load_stage()` into reading (files) and a pure `build_stage_data(identity, source_rows, entity_rows, relationship_rows, label)` that `_load_files/_load_symbols/_load_relationships` feed from any iterable of `(location, dict)`. CLI and `load_stage()` keep their output; all #131 tests stay green.
- [x] 3. Ingestion package, additive only: new module `migration_assistant/adapters/outbound/neo4j_stage_graph.py` (no existing file changed). `find_stage_snapshots` (Stage -> SELECTS_SNAPSHOT -> Snapshot + ExtractionRun run ids), `choose_snapshot` (decision A), `read_snapshot_identity_json`, `read_snapshot_files` (File nodes by `snapshot_id`, not via CodeGraph), and `load_stage_graph(driver, step_id)` running all reads in one READ_ACCESS `execute_read` transaction, reusing `load_entities` / `load_relationships` through a store that queries inside that transaction. Tests: `code-ingestion-pipeline/tests/test_neo4j_stage_graph.py` (8 unit, 4 integration).
- [x] 4. `comparison_source.load_stage_for(stage)` reads Neo4j only: settings from NEO4J_URI (default bolt://localhost:7687) / NEO4J_USER / NEO4J_PASSWORD (no defaults), `verify_connectivity`, `load_stage_graph`, then `stage_data_from_graph` -> `build_stage_data` with `GRAPH_NAMES`. Unit tests in `tests/test_comparison_source.py` (19). `test_comparison_api.py` had to switch to the Neo4j source in this step to stay green (fake graph from the hand-made run folders; folder-only tests removed, see Decisions).
- [x] 5. API tests (`test_comparison_api.py`, already switched to a fake graph in step 4): add 503 when Neo4j is unreachable or refuses the login, with the generic message and no URI / user / password in the response; insufficient_data for an ambiguous stage and for invalid stored data. Done with a `FakeNeo4j` fixture (8 new test cases); 503 message for missing settings no longer names the default URI.
- [x] 6. End-to-end test `tests/integration/test_stage_comparison_neo4j.py` (skipped without `NEO4J_QUERY_TEST_URI`; refuses a non-empty database): persists the cached step-05 / step-06 runs with `Neo4jPersistenceWriter` + `build_context_from_handoff_dir` (not `api.persist_handoff`, which has the hardcoded login); `load_stage_for()` equals `load_stage()` for every StageData field except run_dir; `POST /api/comparison` from Neo4j equals `compare_stages()` on the saved runs (5 components, catalog-service added, 298 symbol changes, 296 relationship changes, 65 file changes).
- [x] 7. Saved-runs wording removed from the API path: `app/main.py` (stale OSError comment and the no-op `run_dir` replace removed, `_HIDE_RUN_DIRS` comment updated), `backend/README.md` (endpoint row, NEO4J_URI/USER/PASSWORD rows instead of COMPARISON_RUNS_DIR, data-source paragraph), `Documentation/stage-comparison.md` (new "Data source in the app" section, decisions, limits, links). `backend/comparison-runs/` kept until step 8 (see Decisions).
- [x] 8. (Last step) Remove `COMPARISON_RUNS_DIR` and both `/app/compare` mounts (`docker-compose.yml`, `docker-compose.tester.yml`), backend gets `NEO4J_USER: neo4j` and `NEO4J_PASSWORD: ${NEO4J_PASSWORD:-change-this}`, Neo4j `NEO4J_AUTH: neo4j/${NEO4J_PASSWORD:-change-this}` (tester healthcheck too); delete `backend/comparison-runs/`, the `.dockerignore` line, the README row; `Documentation/containers.md` section rewritten; frontend 503 message and its two tests; `compose-checks.yml` checks the login. Precondition met: PR #197 merged, develop merged in (fe555b0).
- [x] 9. Full checks from `backend/`: ruff check, ruff format --check, ty, pytest; manual run of POST /api/comparison against a local Neo4j.

Error handling proposal:
- Neo4j unreachable / auth / query failure (`neo4j.exceptions.DriverError`, `Neo4jError`, `OSError`): log the exception server-side, raise `ComparisonSourceUnavailable("The graph database is not reachable; stage comparison is unavailable.")` -> existing 503, no URI or exception text.
- Stage not loaded (no Stage with that step_id or no selected snapshot): `StageDataError(["stage is not loaded in the graph"])` -> `insufficient_data`.
- Snapshot without `snapshot_identity_json`, file without content hash, stored fact that fails validation, symbol in a file not in the inventory: `StageDataError` with a short problem each -> `insufficient_data` (same checks as for saved runs, reused by step 2).

Open decisions for the developer:
- A. A stage can select several snapshots (re-ingestion after code or extractor change leaves the old SELECTS_SNAPSHOT edge; also the same step_id under two projects). Proposal: if exactly one snapshot use it; if several, use the one whose ExtractionRun run_id is the newest timestamped name (same rule as the newest run folder today); if that is not decidable, `insufficient_data` naming the count.
- B. Saved-runs fallback: proposal is to remove it from the API path (no silent fallback) and keep `load_stage()` + CLI for offline use.
- C. Docker cleanup in this PR (step 8) or a follow-up.

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-15 – A: a stage with several snapshots uses the one with the newest extraction run; if not decidable, `insufficient_data`; the rule is documented in a test – developer decision, same rule as "newest run folder" today.
- 2026-12-15 – B: API reads Neo4j only, no saved-runs fallback; `load_stage()` and the CLI stay for offline use – one source of truth, no silent mismatch.
- 2026-12-15 – C: Docker cleanup in this PR as the last step; merge develop first if PR #197 is merged (it touches the same Compose files).
- 2026-12-15 – Do not use the hardcoded `neo4j/change-this` login from `migration_assistant/api.py`; connect with the backend's environment settings.
- 2026-12-15 – Comparison connects with `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` from the environment; no built-in password; missing or wrong -> 503. In step 8 Compose derives the backend's credentials from the same value the Neo4j container starts with (one source). The chat's hardcoded login stays out of scope.
- 2026-12-15 – Step 2: `build_stage_data()` takes `(location, dict)` rows plus a `SourceNames` (how problems name identity and file inventory; defaults = run-folder file names) so problem messages for saved runs stay byte-identical; Neo4j will pass its own names. Rejected: keeping file names hardcoded in messages (would say "sources.jsonl" for Neo4j data).
- 2026-12-15 – Step 3 is a new module `neo4j_stage_graph.py` and does not touch `neo4j.py`, `neo4j_context.py` or `api.py` (other open PRs change the ingestion package; avoid merge conflicts). Deviates from the plan: no `api.load_stage_graph`; the backend creates the driver itself in step 4, because `api._persistence_writer()` has the hardcoded login.
- 2026-12-15 – Read-only: one session with `default_access_mode=READ_ACCESS` and `execute_read`; Neo4j rejects writes in it (tested). One transaction also means stage, files, entities and relationships are read consistently.
- 2026-12-15 – Decision A in code: `choose_snapshot` – one snapshot -> use it (even without a timestamped run); several -> the one whose newest run id matches `^\d{8}T\d{6}Z-` and is largest; any snapshot without such a run, or a tie -> `AmbiguousStage`. Run ids are run folder names (pipeline: `run.name`; persist-handoff: folder name).
- 2026-12-16 – Step 4 error mapping: missing NEO4J_USER/NEO4J_PASSWORD, invalid URI, `DriverError` / `Neo4jError` / `OSError` (down, auth, query failure) -> `ComparisonSourceUnavailable` (503) with a fixed message; the exception is logged with `%r`, never returned. `StageNotLoaded`, `AmbiguousStage`, missing / invalid / foreign snapshot identity, stored nodes that are not valid facts (`ValueError`/`KeyError`) and the existing consistency checks -> `StageDataError` (insufficient_data).
- 2026-12-16 – Driver settings `connection_timeout=5`, `connection_acquisition_timeout=5`, `max_transaction_retry_time=0` plus `verify_connectivity()`: without them a down Neo4j blocks the request for up to 30–60 s (driver retries). Tested with a real driver against a closed port (< 10 s).
- 2026-12-16 – New check only for the graph source: the stored snapshot identity must name the selected snapshot (saved runs never had a second place for the snapshot id). To confirm on real data in step 6.
- 2026-12-16 – Mapping details: File rows leave out absent values so the existing "missing field" check fires; `observed_only` files are skipped (not inventory); the stage of every row is the Stage `step_id`, so the old "run holds stage X, not Y" check is gone; `run_dir` is the label `neo4j/<stage>`; relationship evidence is rebuilt from the source span by `to_record_dict` (real data: step 6).
- 2026-12-16 – API tests removed with the saved-runs path (decision B): newest run folder (now `choose_snapshot` tests), run folder / file without read access, run filed under the wrong stage, unset / missing COMPARISON_RUNS_DIR (replaced by missing NEO4J credentials -> 503).
- 2026-12-16 – Step 5: the 503 message for missing settings is now only "Stage comparison is not configured. Set NEO4J_USER and NEO4J_PASSWORD." – the old text named the default `bolt://localhost:7687`, which a client does not need (found by the new no-server-details assertion). API tests check that no URI, host, port, user or password reaches the response, and that connection errors are logged server-side without the password.
- 2026-12-16 – Step 6: the ticket's "298 symbols, 296 relationships" are the comparison's change counts (symbol / relationship changes), not totals; the test asserts those plus 65 file changes and the full API body.
- 2026-12-16 – Step 6 safety: the end-to-end test skips unless the database is empty and wipes it afterwards, so it can never delete demo data (real snapshot ids are deterministic, a targeted cleanup could hit the demo volume). Uses the documented auth of `NEO4J_QUERY_TEST_URI` servers (neo4j/change-this) as test setup only.
- 2026-12-16 – Confirmed on real data: the stored snapshot identity names the selected snapshot (step-4 check holds), relationship and symbol evidence rebuilt by `to_record_dict` equal the saved JSONL evidence, File nodes give the same 135 / 143 files with hashes, 0 unmapped relationships.
- 2026-12-20 – Step 7: removed the `problem.replace(str(error.run_dir), stage)` in the comparison handler instead of only rewording its comment: with the Neo4j source `run_dir` is the label `neo4j/<stage>` and no problem contains it, so it was a no-op left from the folder source (API tests unchanged and green).
- 2026-12-20 – Step 7 scope: docs that describe the API's data source (`backend/README.md` endpoint row, env table, paragraph; `Documentation/stage-comparison.md`) changed now; everything tied to the Compose mount (`COMPARISON_RUNS_HOST_DIR` row, `Documentation/containers.md` section, `.dockerignore` line, Compose files) stays for step 8 so docs and Compose change together.
- 2026-12-20 – Proposal for `backend/comparison-runs/` (waiting for developer): delete it in step 8, in the same change that removes the two `/app/compare` mounts. Not earlier: "Compose and tester checks" fails when a repo-relative bind mount source is missing, and Compose would create the folder as root otherwise. Not kept: the API no longer reads it, and the CLI takes any run folder (e.g. `.cache/compare`), so keeping it would only mislead.
- 2026-12-20 – Developer approved: delete `backend/comparison-runs/` in step 8 together with the mounts, `COMPARISON_RUNS_DIR`, the `.dockerignore` line and the Compose docs.
- 2026-12-20 – Neo4j login in Compose: one variable `NEO4J_PASSWORD` (default `change-this`, user fixed `neo4j` as Neo4j's `NEO4J_AUTH` requires) feeds `NEO4J_AUTH`, the tester healthcheck and the backend's `NEO4J_USER`/`NEO4J_PASSWORD`. Compose cannot build `NEO4J_AUTH` from a YAML anchor, so the interpolation appears in each place; `compose-checks.yml` now enforces that they match (renders every combination with the default and with `NEO4J_PASSWORD=compose-check-password`; fails if the backend login differs from `NEO4J_AUTH`, does not follow the variable, or the healthcheck uses another password; messages never print the password). Not added to `.env.example`: changing the password would break ingestion and chat, which still use the fixed login in `migration_assistant/api.py` (out of scope).
- 2026-12-20 – Frontend 503 text now: "The stage comparison is unavailable (HTTP 503): the server cannot read the analyzed stages from the graph database. Ask an administrator to check the Neo4j connection." Tests mock the backend's real 503 detail.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-15 – backend/: `uv run ruff format tests/test_stage_compare.py && uv run ruff check tests/test_stage_compare.py && uv run ty check tests/test_stage_compare.py` – clean (format reflowed long lines).
- 2026-12-15 – backend/: `uv run pytest tests/test_stage_compare.py tests/test_comparison_api.py -q` – 58 passed, 0 skipped; new `test_load_stage_reads_every_stage_data_field` and pinned totals in `test_real_step_05_to_step_06` (real cached runs present, no Neo4j needed).
- 2026-12-15 – backend/: `uv run ruff format --check app/ tests/ && uv run ruff check app/ tests/ && uv run ty check app/ tests/` – clean after step 2 (B008 fixed with module constant `RUN_FOLDER_NAMES`).
- 2026-12-15 – backend/: `uv run pytest tests/test_stage_compare.py tests/test_comparison_api.py -q` – 58 passed, 0 skipped after step 2 (incl. characterization tests from step 1 and the real step-05/06 run).
- 2026-12-15 – backend/: `uv run pytest -q -rs` – 321 passed, 39 skipped; all skips need NEO4J_TEST_URI / NEO4J_QUERY_TEST_URI / REFERENCE_SOURCE, none in stage comparison.
- 2026-12-15 – backend/: `uv run ruff format code-ingestion-pipeline/ && uv run ruff check . && uv run ty check` plus `uv run ty check <new module> <new test>` – clean (test facts built with `model_validate`, as in the existing tests, so ty accepts them).
- 2026-12-15 – Disposable Neo4j: `docker run --rm -d --name amos-neo4j-stage-graph-test -p 127.0.0.1:17687:7687 -e NEO4J_AUTH=neo4j/test-only-password neo4j:2026.10.2` (stopped afterwards).
- 2026-12-15 – backend/code-ingestion-pipeline/: `NEO4J_TEST_URI=bolt://localhost:17687 uv run --locked --project .. pytest tests/test_neo4j_stage_graph.py tests/test_neo4j_persistence.py -q` – 36 passed (12 new incl. 4 real-Neo4j: round trip equals persisted facts, newest run wins, unknown stage, write rejected in read transaction; existing persistence tests unchanged). No test nodes left in the database afterwards (checked with cypher-shell).
- 2026-12-15 – backend/: `uv run pytest -q` – 329 passed, 43 skipped (the 4 new integration tests skip without NEO4J_TEST_URI).
- 2026-12-16 – backend/: `uv run ruff format tests/ app/ && uv run ruff check . && uv run ty check` – clean (driver mock passed in as fixture instead of `type: ignore`).
- 2026-12-16 – backend/: `uv run pytest tests/test_comparison_source.py tests/test_comparison_api.py tests/test_stage_compare.py -q` – 72 passed (no Neo4j; driver and `load_stage_graph` replaced, except the fail-fast test with a real driver on 127.0.0.1:9).
- 2026-12-16 – backend/: `uv run pytest -q` – 343 passed, 43 skipped (skips need NEO4J_TEST_URI / NEO4J_QUERY_TEST_URI / REFERENCE_SOURCE).
- 2026-12-16 – backend/: `uv run ruff format tests/ app/ && uv run ruff check . && uv run ty check` – clean after step 5.
- 2026-12-16 – backend/: `uv run pytest tests/test_comparison_api.py tests/test_comparison_source.py tests/test_stage_compare.py -q` – 80 passed (no Neo4j; fake graph). First run failed 3 tests: default URI in the 503 message (fixed in `comparison_source.py`) and the test helper taking the stage from the first file (now from the folder name).
- 2026-12-16 – backend/: `uv run pytest -q` – 351 passed, 43 skipped (skips need NEO4J_TEST_URI / NEO4J_QUERY_TEST_URI / REFERENCE_SOURCE).
- 2026-12-16 – Disposable Neo4j: `docker run --rm -d --name amos-neo4j-161-e2e -p 127.0.0.1:17688:7687 -e NEO4J_AUTH=neo4j/change-this neo4j:2026.10.2`; stopped and removed afterwards (`docker ps -a` shows no amos-neo4j container).
- 2026-12-16 – backend/: `NEO4J_QUERY_TEST_URI=bolt://localhost:17688 uv run pytest tests/integration/ -q` – 7 passed (3 new on cached step-05 `20261128T122354Z-4ub8fsl1` / step-06 `20261128T122545Z-4ut4mwtx`, 4 existing catalog chat tests); passed on the first run; database had 0 nodes afterwards (cypher-shell).
- 2026-12-16 – Guard check: created one `:Demo` node, reran the new test – 3 skipped ("must point to an empty database"), node still there.
- 2026-12-16 – backend/: `uv run ruff format tests/ && uv run ruff check . && uv run ty check` – clean; `uv run pytest -q` – 351 passed, 46 skipped (3 new integration tests skip without NEO4J_QUERY_TEST_URI).
- 2026-12-20 – After the developer merged origin/develop (fe555b0): backend/ `uv sync --locked`, `ruff format --check .`, `ruff check .`, `ty check` – clean; `uv run pytest tests/test_comparison_source.py tests/test_comparison_api.py tests/test_stage_compare.py code-ingestion-pipeline/tests/test_neo4j_stage_graph.py -q` – 88 passed, 4 skipped (real-Neo4j tests); `uv run pytest -q` – 386 passed, 48 skipped.
- 2026-12-20 – CI reproduction for PR #202 (head bd0c64d; triggered workflows: Backend checks, Container images, Work files guard; Compose/Frontend/SBOM not triggered by the changed paths): "Backend checks / Python 3.12" steps exactly as in the workflow (ruff check, ruff format --check, ty, `pytest -ra` with NEO4J_*/REFERENCE_SOURCE unset, compileall, /api/health) – all green on a fresh clone of fe555b0 (385 passed, 49 skipped), on bd0c64d alone (350 passed), and on bd0c64d merged with each develop state that changed backend/ (1a216a0: 371 passed, 82516c1: 379, 7232e77: 385). Not reproducible: "Graph integration" (`scripts/verify_catalog_neo4j.py`) and "Container images" (hadolint + build) – Docker Desktop not running; static check: backend/Dockerfile copies the whole `migration_assistant` package and this PR changes neither Dockerfile nor dependencies.
- 2026-12-20 – Step 7: backend/ `uv run ruff check . && uv run ruff format --check . && uv run ty check` – clean; `uv run pytest tests/test_comparison_source.py tests/test_comparison_api.py tests/test_stage_compare.py -q` – 80 passed; `uv run pytest -q` – 386 passed, 48 skipped; all relative links in `Documentation/stage-comparison.md` resolve.
- 2026-12-20 – Step 8, Compose check script extracted from `compose-checks.yml` to the scratchpad and run with the Windows Docker CLI (`docker compose config` needs no engine; `WSLENV` forwards `SUNSETTRACKER_LOCAL_REFERENCE` and `NEO4J_PASSWORD`): all 6 combinations render; login check passes. Bind-mount part reports false "missing" mounts because the Windows CLI renders `\\wsl.localhost\...` UNC paths – unrelated mounts, to recheck with the Linux CLI. Negative test: backend password hardcoded in a temporary `docker-compose.yml` copy -> login check fails as intended (file restored).
- 2026-12-20 – Step 8: backend/ `uv run ruff check . && uv run ruff format --check . && uv run ty check` – clean; `uv run pytest -q` – 386 passed, 48 skipped; repo-wide grep finds no `comparison-runs`, `COMPARISON_RUNS*`, `/app/compare` or old 503 text left. Frontend checks not run yet (no Node in WSL; `node_modules` are Linux builds, so run in `node:22` once Docker works).
- 2026-12-20 – Step 8, Docker checks (Docker Desktop 29.9.3, Linux CLI in WSL), on the uncommitted working tree:
  - Compose check script from `compose-checks.yml`: all 6 combinations OK, login check OK, all bind mounts verified (the earlier "missing" mounts were an artifact of the Windows CLI).
  - Graph integration: backend/ `uv run --locked python scripts/verify_catalog_neo4j.py` – 5 passed, 0 skipped.
  - Container images: hadolint (`latest` image; CI uses hadolint-action v3.1.0) clean for both Dockerfiles; `docker build` of backend and frontend succeeds.
  - Frontend job on a copy of `frontend/` in `node:22` and `node:20`: `npm ci`, lint, typecheck, test (16 files, 100 tests), build – all green.
  - Launcher scripts: `bash -n` OK; shellcheck 0.9.0 clean, newest shellcheck reports SC2337 (see Noticed). `run-tester.ps1` parse not run (file unchanged).
  - SBOM workflow (now triggered by the `docker-compose.yml` change): unit tests (2) and license gate on the committed `sbom.spdx.json` OK; SBOM regeneration and the BSI conformance check not run.
- 2026-12-20 – `POST /api/comparison` in the running stack: separate project `amos161smoke` (`docker-compose.yml` + override with locally built images, ports 18000/13000/17690). Empty graph -> 200 `insufficient_data` for both stages. After `persist-handoff --stage` of the cached step-05 / step-06 runs -> 200 `ready`, 5 components, 298 symbol / 296 relationship / 65 file changes, catalog-service added; body equals `compare_stages()` on the saved runs, directly (4.6 s, first call) and through the frontend proxy (1.6 s). Neo4j stopped -> 503 generic message in 3.6 s, `/api/health` still 200, details only in the backend log, password not logged.
- 2026-12-20 – Second stack `amos161pw` with `NEO4J_PASSWORD=other-smoke-password`: cypher-shell logs in with it and the comparison connects (200 `insufficient_data`, not 503), so both containers follow the one variable. Both stacks, their volumes and the images built or pulled for this were removed; existing containers and volumes untouched.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- 2026-12-15 – `migration_assistant/api.py` `_persistence_writer()` hardcodes Neo4j auth `("neo4j", "change-this")` and reads only `NEO4J_URI`; credentials should come from env.
- 2026-12-15 – `read_snapshot_context()` reaches File nodes only through `CodeGraph -[:HAS_FILE]->`; a component without a CodeGraph shows no files there.
- 2026-12-16 – (fixed in step 7) `app/main.py` comparison handler still says "An OSError message can contain the run folder"; wording is from the saved-runs source. Belongs to step 7 (docs/comments), harmless meanwhile.
- 2026-12-20 – Frontend tests (`DiffInterface.test.tsx`, `stageComparisonApi.test.ts`) mock a 503 with detail "COMPARISON_RUNS_DIR is not set". Only mock data, still passes; could use the new message in step 8 for accuracy.
- 2026-12-20 – Docker CLI in WSL uses the Docker Desktop context (`npipe`); when Docker Desktop is not running, the container-based checks cannot run locally.
- 2026-12-20 – `run-tester.sh:47` (`... | grep -Eq` under pipefail) gets warning SC2337 from the newest shellcheck, not from 0.9.0. Not changed by this branch; "Tester launcher scripts" would fail once the CI runner ships a newer shellcheck.
