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

Status: backend API, Compose mount, frontend and the unreadable-runs fix committed on PR #194 (last
3855455). Not committed: "In the app" section and new title in `Documentation/stage-comparison.md`
(plan step 6), relationship comment in `DiffInterface.tsx` aligned with the doc, this file's updates. Plan
steps 4 and 5 moved to a follow-up PR after #196 (see Decisions). The browser test after `chmod -R o+rX`
passed against the rebuilt backend. All plan steps are done or moved. Next step: developer commits, then runs
`python3 scripts/work_package.py finish` before marking PR #194 ready for review.
Blockers: none for PR #194; the follow-up waits for #196 (#159).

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
- [x] 3. Frontend: reuse the #97 stage selection, call the API, replace mock results, show loading,
  errors and insufficient data; frontend tests. Client `frontend/src/services/stageComparisonApi.ts`, types
  `frontend/src/types/stageComparison.ts`, view `frontend/src/components/diff/DiffInterface.tsx`.
- [x] 4. moved to follow-up (after #196): Replace the body of `load_stage_for` with Neo4j reads once #159
  persists stage, component and file context; retrieve commit-pinned source evidence through the agreed
  approach.
- [x] 5. moved to follow-up (after #196): Run the workflow in the containerized stack; end-to-end test
  step-05 → step-06 on persisted data.
- [x] 6. Document the comparison workflow and its current limitations.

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
- 2026-12-12 – The view compares `comparison.legacy.stepId` → `comparison.target.stepId` of the active #97
  comparison (`useComparison`); no second stage picker. The result covers all components of both stages,
  also for the single-component #97 comparisons (`catalog-monolith-to-service`,
  `monolith-step-05-to-step-06`), which therefore show the same step-05 → step-06 result. – The backend
  compares whole stages. Rejected: filtering components to the selection's members (the cross-repo
  comparison names different repositories per side, so it would hide changes).
- 2026-12-12 – The comparison runs on a "Compare stages" button, not on selection. – The real step-05 →
  step-06 body is about 520 KB; browsing comparisons should not trigger requests. Same interaction as the
  former "Explain changes" button.
- 2026-12-12 – View state is one record per stage pair (`loading` / `error` / `done`), so a response always
  lands on the pair that asked for it and switching back shows the cached result; requests are aborted on
  unmount. Replaces the mock's four per-(comparison, component) maps.
- 2026-12-12 – The parser types only displayed fields (drops observation ids and content hashes) and returns
  a union: for `insufficient_data` it keeps only stages and problems, so the UI cannot render a change from
  that state even if a body carried lists. Any unexpected shape throws one message
  ("…returned an invalid stage comparison.").
- 2026-12-12 – 503 is shown as "Comparison data is not configured on the server (HTTP 503)" plus the
  backend detail; other HTTP and network errors keep the shared `http.ts` messages.
- 2026-12-12 – Relationship counts show "–" for modified/moved/moved_modified. – Relationships are compared
  as a set (only added/removed/unchanged); a 0 would suggest these statuses were checked. Unmapped
  relationships are shown as a notice ("not compared and not shown as changes").
- 2026-12-12 – Lists are grouped per component like the backend counts: relationships by source component,
  else target component; symbols and relationships without a component go to an "External symbols" card.
- 2026-12-12 – Evidence is shown as returned (`git:<repo>@<sha>:<path>#L…`), SHA shortened to 8 characters,
  full text in `title`; no links yet. – The agreed source retrieval approach belongs to plan step 4.
- 2026-12-12 – Removed the component pair selector and the "not same repository" card from `DiffInterface`;
  they only served the mock Git diff. Heading renamed to "Stage comparison" (`App.test.tsx` adjusted, also
  the cross-repo assertion now checks the earlier/later stages). The nav label "Git Comparisons" is unchanged.
- 2026-12-12 – Supersedes "nav label unchanged" above (developer's request): the nav label of the `diff`
  view is now "Stage Comparison" in `services/viewRouting.ts`; route `/diff` and view id `diff` stay, so
  existing links keep working. `App.test.tsx` finds the tab by the new label; the `frontend/README.md`
  feature list now describes the stage comparison instead of the former mock Git diff workflow.
- 2026-12-12 – `load_stage_for` turns any `OSError` while listing or loading a stage's run into
  `StageDataError` with the single problem `cannot read saved run (<reason>)` (`permission denied` for
  `PermissionError`, otherwise the lowercased `strerror`); the endpoint prefixes the stage, e.g.
  `step-05: cannot read saved run (permission denied)`. A `StageDataError` that `load_stage` raised from an
  `OSError` ("unreadable data: …") is rewritten the same way. – Fixes the browser-test 500: run folders are
  mode 700 (`tempfile.mkdtemp`) and the container user UID 10001 cannot read them, and `Path.is_file` in
  `load_stage`'s file check raises `PermissionError` outside its `try`. The message is built without
  `str(error)`, so no host or container path reaches the response. `stage_compare.py` stays unchanged.
  Rejected: changing the image's UID or the ingestion's folder mode (outside this ticket); the fix is
  documented as `chmod -R o+rX <runs dir>` instead.
- 2026-12-12 – PR #194 delivers the backend API (`POST /api/comparison`), the Docker Compose mount of saved
  runs and the frontend view; it is "Part of #161", so #161 stays open. Plan steps 4 (Neo4j source and
  commit-pinned source retrieval) and 5 (containerized end-to-end test step-05 → step-06 on persisted data)
  move to a follow-up PR after PR #196 (#159) is merged. – Both need stage, component and file context in
  Neo4j, which only #196 provides; waiting would hold back the finished, reviewed API, Docker and frontend
  work. Until then the comparison reads saved runs from `COMPARISON_RUNS_DIR`, and the acceptance criteria
  on Neo4j-backed data, source retrieval and the end-to-end test remain open on #161.
- 2026-12-12 – Supersedes the wording "Relationships are compared as a set" in the "–" for relationship
  counts entry above: relationships are compared as counts per key (as in the Decisions section of
  `Documentation/stage-comparison.md`), so going from 1 to 2 copies of a key is one addition. They still
  only get added, removed or unchanged, so the "–" display stays as decided. The matching comment in
  `DiffInterface.tsx` (`RELATIONSHIP_STATUSES`) now says "compared as counts per key".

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
- 2026-12-12 – `frontend/`: no Linux Node in this WSL, so all checks ran in `node:22-alpine` (image of
  `frontend/Dockerfile`, Node v22.24.0) with the checkout bind-mounted and `node_modules` in a Docker volume:
  `npm ci`, then `npm run lint` – passed; `npm run typecheck` – passed; `npm test` – 14 files, 93 tests
  passed (one act() warning from the untouched `LegalNotices.test.tsx`); `npm run build` – passed (existing
  chunk-size warning); `dist/` removed afterwards. Node 20 (second CI matrix entry) not run. New tests:
  `stageComparisonApi.test.ts` (request body and URL, ready parsing, insufficient_data drops lists, 9 invalid
  payloads, 503 `ApiError`, unreachable backend) and `DiffInterface.test.tsx` (ready with counts, categories,
  lists and evidence; stage pair switch and cache; insufficient_data; 503, 500 and invalid payload; loading).
  All fetch-mocked; fixture in `src/test/stageComparisonFixtures.ts` follows the real step-05 → step-06 body
  (fields checked against a TestClient response with `COMPARISON_RUNS_DIR=code-ingestion-pipeline/.cache/compare`).
  Not run: the view in a browser against the backend.
- 2026-12-12 – `frontend/`, same `node:22-alpine` container setup as above, after renaming the nav label:
  `npm run lint` – passed; `npm run typecheck` – passed; `npm test` – 14 files, 93 tests passed;
  `npm run build` – passed (existing chunk-size warning); `dist/` removed. Node 20 and a browser check not run.
- 2026-12-12 – Browser test (developer) against the Compose backend with
  `COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare`: "Compare stages" step-05 →
  step-06 – HTTP 500, `PermissionError` reading `/app/compare/step-05/<run>/snapshot-identity.json`.
  Cause: ingestion run folders have mode 700, the container runs as UID 10001. Led to the decision above.
- 2026-12-12 – `backend/`: `uv run --locked pytest tests/test_comparison_api.py -q` – 15 passed. New:
  `test_run_folder_without_read_access_is_insufficient_data` (run folder `chmod 000`, skipped as root; ran
  here) and `test_unreadable_run_file_is_insufficient_data` (`Path.read_text` raises `PermissionError` for
  the later run); both expect `200`, `insufficient_data`, problems
  `["step-b: cannot read saved run (permission denied)"]` and no `tmp_path` in the body.
- 2026-12-12 – `backend/`: `uv run --locked pytest -ra` – 296 passed, 29 skipped, 4 warnings (same skips and
  graphify warnings as before); `uv run --locked ruff check`, `ruff format --check`, `ty check` – all passed.
  Not run: the browser test again after `chmod -R o+rX` (developer).
- 2026-12-12 – Docs (plan step 6): `Documentation/stage-comparison.md` renamed to "Stage comparison (CLI and
  app)" and given an "In the app" section (using the Stage Comparison tab, saved runs via
  `COMPARISON_RUNS_DIR` with a link to `containers.md#saved-runs-for-the-stage-comparison`, the
  `chmod -R o+rX` note, current limits: relationships only added/removed, evidence not linked, Neo4j source
  after #159 / PR #196). Repo root: `grep -rn -i 'stage-comparison-cli\|stage-comparison.md#'` without
  `node_modules` and `.git` – no matches, so no link used the old heading anchor. UI steps checked against
  `Navbar.tsx` (Comparison selector) and `DiffInterface.tsx` ("Compare stages" button). Not checked: the
  Markdown rendered on GitHub.
- 2026-12-12 – `frontend/`, after aligning the relationship comment in `DiffInterface.tsx`: same
  `node:22-alpine` setup (Node v22.24.0, existing `sunset-fe-node-modules` volume, no `npm ci`):
  `npm run lint` – passed; `npm run typecheck` – passed; `npm test` – 14 files, 93 tests passed.
  Not run: `npm run build`, Node 20, browser check.
- 2026-12-12 – Browser test repeated (developer) after `chmod -R o+rX` on the saved runs, with the rebuilt
  backend container: Stage Comparison tab, "Compare stages" step-05 → step-06 – full `ready` result:
  5 components, 65 files, 298 symbols, 296 relationships; catalog-service added, monolith modified with
  20 moved and 9 moved + modified files. Same counts as the TestClient call on 2026-12-10. Resolves the
  HTTP 500 from the earlier browser test.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- `COMPARISON_RUNS_DIR` is not yet set in `docker-compose*.yml` or documented in `backend/README.md`;
  belongs to plan steps 5 and 6 of this ticket (or disappears with Neo4j loading).
  (2026-12-11: done in plan step 2a.)
- `backend/README.md` API table does not list `POST /api/comparison` yet (plan step 6).
  (2026-12-12: added.)
- `backend/.dockerignore` does not exclude `comparison-runs/`: runs copied there are sent with the
  `docker build backend` context (not copied into the image, only slower builds). Consider adding it.
  (2026-12-11: done, see Decisions.)
- With the stage comparison in `DiffInterface`, the frontend no longer uses `services/diffApi.ts`
  (`explainDiff`, `listRepositories`) or `DiffExplanation`, `DiffFile`, `DiffRequest`, `Repository` in
  `types/diff.ts` (`RepositoryProvider` is still used); the backend mocks `POST /api/diff/explain` and
  `GET /api/repositories` have no frontend caller. `pairComparisonMembers` and `ComponentComparisonPair`
  are only used by `comparisons.test.ts`. Not deleted in this PR.
- The nav label "Git Comparisons" (`services/viewRouting.ts`) no longer describes the view (stage comparison).
  (2026-12-12: renamed to "Stage Comparison", see Decisions.)
- `LegalNotices.test.tsx` logs an act() warning ("closes when the close button is clicked").
