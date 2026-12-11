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

Status: backend API (d340019) and Compose mount (7fa8d6b) committed on PR #194. CI fix for "Compose
configuration and bind mounts" (default mount source now the tracked `backend/comparison-runs/`) done and
validated locally on a clean worktree. Not committed; developer reviews and commits.
Next step: after the developer's commit and green CI, plan step 3 (frontend: call `POST /api/comparison`
from the #97 stage selection).
Blockers: Neo4j-backed loading (plan step 4) waits for #159.

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Reproduce the behaviour to preserve through one real caller: the existing
  `tests/test_stage_compare.py::test_real_step_05_to_step_06` runs the #131 comparison on local step-05/06 runs.
- [x] 2. Backend API, no frontend: `POST /api/comparison` (`app/main.py`) with `{earlierStage, laterStage}`,
  answering with the existing `StageComparison` by alias. Data comes only from
  `load_stage_for(stage)` (`app/comparison_source.py`), which for now reads the newest run under
  `$COMPARISON_RUNS_DIR/<stage>/`. Tests: `tests/test_comparison_api.py`.
- [x] 2a. Docker (Adrian's review on PR #194): backend service in `docker-compose.yml` and
  `docker-compose.tester.yml` gets `COMPARISON_RUNS_DIR=/app/compare` and a read-only bind mount of
  `${COMPARISON_RUNS_HOST_DIR:-./backend/code-ingestion-pipeline/.cache/compare}`; both variables documented
  in `backend/README.md` and `Documentation/containers.md`. Interim until #159 / PR #196.
- [ ] 3. Frontend: reuse the #97 stage selection, call the API, replace mock results, show loading,
  errors and insufficient data; frontend tests.
- [ ] 4. Replace the body of `load_stage_for` with Neo4j reads once #159 persists stage, component and file
  context; retrieve commit-pinned source evidence through the agreed approach.
- [ ] 5. Run the workflow in the containerized stack; end-to-end test step-05 → step-06 on persisted data.
- [ ] 6. Document the comparison workflow and its current limitations.

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-10 – The endpoint calls `load_stage_for` per stage and then the unchanged `compare_stage_data`;
  it does not call `compare_stages(run_dir, run_dir)`. – `compare_stages` takes paths and writes them into
  `problems` and `StageRef.run_dir`; the API must identify stages by name only. Its insufficient-data
  shape is rebuilt in the endpoint (state, both `StageRef`s, problems, no partial result).
- 2026-12-10 – `load_stage_for` lives in its own module `app/comparison_source.py` and returns the existing
  `StageData`. – It is the only place that knows the data source; #159 can swap folders for Neo4j without
  touching the endpoint or the comparison.
- 2026-12-10 – Newest run = last subfolder name in sort order. – Ingest names runs `<UTC timestamp>-<suffix>`;
  the existing real-run test picks runs the same way. Rejected: modification time (changes when copying).
- 2026-12-10 – A run whose `sources.jsonl` names another stage than its folder is `insufficient_data`. –
  Otherwise a misplaced run would be reported under the wrong stage name.
- 2026-12-10 – Stage names must match `^step-[a-z0-9-]+$` (max 50), shared with `ChatRequest.step_id` as
  `StageId` in `app/schemas.py`; same or blank stage → 422 via Pydantic. – Also stops path traversal,
  since the stage becomes a folder name.
- 2026-12-10 – 503 when `COMPARISON_RUNS_DIR` is unset *or* not an existing folder. – Both are server
  configuration errors, not missing stage data; the message names the variable, not the path.
- 2026-12-10 – `runDir` is removed with `response_model_exclude`; problem texts are prefixed with the stage
  and have the run folder replaced by the stage name. – Keeps `stage_compare.py` unchanged (its CLI and
  Markdown report still need `run_dir`). Known gap: the generated OpenAPI schema still lists `runDir` as
  required in `StageRef`, although responses never contain it. Fixing it needs a change to `StageRef`
  (e.g. an API-only model); left for the developer to decide before the frontend types are written.
- 2026-12-10 – Resolves the `runDir` OpenAPI gap above (developer's choice): `StageRef.run_dir` is now
  `str | None = None` in `stage_compare.py`, no separate API model. The CLI always sets it, so its
  output is unchanged; the API still removes it with `response_model_exclude`, because
  `compare_stage_data` fills it with the local path; the insufficient-data response builds `StageRef`
  without it.

- 2026-12-11 – Saved runs reach the container through a read-only bind mount at `/app/compare`, host folder
  overridable with `COMPARISON_RUNS_HOST_DIR` (default: the local `.cache/compare`). – Requested in Adrian's
  review; read-only because the API only reads runs. `/app/compare` does not collide with the image's
  `/app/app`, `/app/schemas` etc. Short volume syntax, so Docker creates a missing host folder empty and the
  API then answers `insufficient_data` instead of `503`. Only the backend service changes; the tester
  `ingestion` service and the `graph-run` volume stay as they are. Interim: removed with Neo4j loading (#159).
- 2026-12-11 – Supersedes the default in the entry above: the Compose default host folder is now the
  tracked `backend/comparison-runs/` (only `README.md` and a `.gitignore` that ignores everything else);
  local runs are used with `COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare`. –
  CI "Compose configuration and bind mounts" (`compose-checks.yml`) requires every repo-relative bind
  source to exist in a clean checkout, and `.cache/compare` is git-ignored, so PR #194 failed. Rejected:
  changing the CI check (it guards all mounts), and creating the folder in the workflow (hides the problem
  for testers with a fresh clone). The folder is outside `.cache` so a pipeline cache cleanup cannot remove
  it. The Dockerfile copies only named folders, so the runs never end up in the image. Interim with the
  mount: removed with Neo4j loading (#159 / PR #196).
- 2026-12-11 – `backend/.dockerignore` excludes `comparison-runs`. – Runs there reach the container only
  through the read-only bind mount; without the entry, `docker build backend` would send every copied run
  as build context (slower builds, never used by the Dockerfile, which copies only named folders). Resolves
  the matching item under "Noticed, out of scope".

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-10 – `backend/`: `uv run --locked pytest -ra` – 293 passed, 29 skipped, 4 warnings. – Skips:
  Neo4j integration (no `NEO4J_TEST_URI`), real reference source (no `REFERENCE_SOURCE`). Warnings come from
  graphify in the ingestion pipeline tests. `test_real_step_05_to_step_06` ran (not skipped) on the local
  `.cache/compare` runs. New `tests/test_comparison_api.py`: 12 passed (ready, newest run, no run, missing
  file, wrong stage, 5 × 422, unset env 503, missing folder 503); mock LLM, no Neo4j.
- 2026-12-10 – `backend/`: `uv run --locked ruff check`, `uv run --locked ruff format --check`,
  `uv run --locked ty check` – all passed.
- 2026-12-10 – `backend/`: manual TestClient call with
  `COMPARISON_RUNS_DIR=code-ingestion-pipeline/.cache/compare`, `{"earlierStage": "step-05", "laterStage":
  "step-06"}` – 200, `ready`, snapshots `9bb94aae…` / `13ecec1f…`; catalog-service added, db2, frontend-dojo,
  monolith, proxy modified; 65 file, 298 symbol, 296 relationship changes; no `.cache` path in the body.
  `step-05` → `step-07` (no run) – 200 `insufficient_data`, `["step-07: no analyzed run for this stage"]`.
- 2026-12-10 – `backend/`: after making `StageRef.run_dir` optional: `uv run --locked pytest -ra` – 294 passed,
  29 skipped (same skips and graphify warnings as above); new `test_openapi_does_not_require_run_dir` passes.
  `uv run --locked ruff check`, `ruff format --check`, `ty check` – all passed.
- 2026-12-10 – `backend/`: CLI unchanged: `python -m app.stage_compare <step-05 run> <step-06 run>` versus the
  `HEAD` version of `stage_compare.py` (copied with `git show`, run from the scratchpad) – identical stdout
  (91 lines), exit 0; both with a missing folder – identical output, exit 2.

- 2026-12-11 – repo root: `docker compose config` and `docker compose -f docker-compose.tester.yml config` –
  both valid; each backend service shows `COMPARISON_RUNS_DIR: /app/compare` and a bind mount
  `…/backend/code-ingestion-pipeline/.cache/compare` → `/app/compare`, `read_only: true`. Diff of the
  resolved config against the `HEAD` files (copied with `git show` to the scratchpad) shows only these
  additions, so all existing environment entries and volumes are unchanged. `COMPARISON_RUNS_HOST_DIR=/tmp/xyz
  docker compose config` resolves the mount source to `/tmp/xyz`. Not run: `docker compose up` and a
  request against the container (developer tests this), including the UID 10001 read access to the host
  files and the creation of a missing host folder.

  - 2026-12-11 – Repository root, `docker compose up -d --build backend`; `docker compose exec backend ls /app/compare` listed step-05 and step-06; POST /api/comparison {step-05, step-06} via /docs returned 200 from the container (moved / moved_modified monolith files with commit-pinned evidence); `docker compose down`.
- 2026-12-11 – CI fix, clean checkout: CI script copied from `.github/workflows/compose-checks.yml` to the
  scratchpad; `git worktree add --detach <scratchpad>/wt-161 HEAD` (7fa8d6b, no `.cache`). On HEAD:
  `python3 compose_check.py` – exit 1, `missing repo-relative bind mount:
  backend/code-ingestion-pipeline/.cache/compare` for dev, dev+env-example, tester, tester+linux (same
  failure as CI). Then the uncommitted diff (`git diff HEAD | git apply`) and the two files
  `git ls-files -o --exclude-standard` lists (`backend/comparison-runs/.gitignore`, `README.md`) copied in:
  exit 0, all four combinations OK, verified mounts include `backend/comparison-runs`. In the worktree a
  file `comparison-runs/step-05/run1/sources.jsonl` is ignored (`.gitignore:2:*`), only README and
  `.gitignore` show as untracked. `COMPARISON_RUNS_HOST_DIR=/tmp/xyz` resolves the source to `/tmp/xyz`.
  Worktree removed afterwards. In the main checkout,
  `COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare docker compose config`
  resolves to the existing local runs (step-05, step-06). Not run: `docker compose up` with the new
  default (expected: `insufficient_data` for every stage) and the real CI run.
- 2026-12-11 – repo root: temporary file `backend/comparison-runs/step-99/r/f`, then `docker build --no-cache
  -f <scratchpad>/ctx.Dockerfile backend` (busybox, `COPY . /ctx`, `find /ctx -path "*comparison-runs*"`) –
  `find` printed nothing, so the folder is excluded from the build context; temporary file removed. The real
  backend image was not rebuilt.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- `COMPARISON_RUNS_DIR` is not yet set in `docker-compose*.yml` or documented in `backend/README.md`;
  belongs to plan steps 5 and 6 of this ticket (or disappears with Neo4j loading).
  (2026-12-11: done in plan step 2a.)
- `backend/README.md` API table does not list `POST /api/comparison` yet (plan step 6).
- `backend/.dockerignore` does not exclude `comparison-runs/`: runs copied there are sent with the
  `docker build backend` context (not copied into the image, only slower builds). Consider adding it.
  (2026-12-11: done, see Decisions.)
