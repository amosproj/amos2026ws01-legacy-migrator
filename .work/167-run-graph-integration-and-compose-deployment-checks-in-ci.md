# #167 5 - Refactor: Run graph integration and Compose deployment checks in CI

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/167 · Branch: `167-run-graph-integration-and-compose-deployment-checks-in-ci` · Base: `develop@be7369f`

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
2. I want / need GitHub Actions to run the reproducible Neo4j graph integration check on backend changes and validate Compose configurations and tester scripts when overlays or launchers change,
3. So that regressions in graph-backed citations, Compose overlays, or tester launchers are caught before merge without disrupting image publication or SBOM generation.

#### Acceptance criteria
* `.github/workflows/backend-tests.yml` updates its unit-test step to the unified `uv run --locked pytest -ra` discovery from #163 (covering both `backend/tests/` and `backend/code-ingestion-pipeline/tests/` with visible skip reasons), adds `workflow_dispatch` and `concurrency`, and adds a parallel `graph-integration` job that runs the documented Neo4j integration command delivered by #163 verbatim on `pull_request` and `push` to `develop` and `main` whenever `backend/**`, `.github/workflows/backend-tests.yml`, or the #163 integration command file changes.
* The `graph-integration` job reports a failure if Neo4j cannot start, the required Catalog citation or `commit_sha_mismatch` check fails, or the required integration test is unexpectedly skipped. It runs without private reference repositories, GitHub credentials, or Ollama.
* A new workflow `.github/workflows/compose-checks.yml` runs fast, static deployment checks on `pull_request` and `push` to `develop` and `main` (plus `workflow_dispatch`) when any `docker-compose*.yml`, `run-tester.sh`, `run-tester.ps1`, `.env.example`, `backend/code-ingestion-pipeline/tester_ingest.py`, `backend/code-ingestion-pipeline/config/**`, or `.github/workflows/compose-checks.yml` changes:
  * Validates every supported base-and-overlay Compose combination present on `develop` via `docker compose -f ... config -q` (supplying placeholder values for required `${VAR:?}` variables such as `GRAPH_RUN_DIR` and `REFERENCE_SOURCE`) and fails if any root `docker-compose*.yml` file is omitted from validation.
  * Verifies that every repository-relative host bind-mount path resolved from those Compose configurations exists on disk.
  * Validates tester script syntax with `bash -n` and `shellcheck -S warning` on `run-tester.sh` and PowerShell AST parsing via `pwsh` on `run-tester.ps1`.
* A PR changing only a tester Compose overlay triggers `compose-checks.yml` and passes without triggering `container-images.yml` or `sbom.yml`.
* `.github/workflows/container-images.yml` (Dockerfile lint, image builds, GHCR publication, provenance attestation, and `v*` tag triggers) and `.github/workflows/sbom.yml` (SBOM generation, conformance, license gate, and attestation) remain unchanged and passing.
* All existing CI checks (`Backend checks`, `Frontend checks`, `Container images`, `SBOM and legal notices`, and `Work files guard`) continue to pass.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153, marked as **blocked by** #163, with one completed `## Refactoring work package` comment covering scope, behaviour to preserve, dependencies, and repeatable validation.
* Reviewed PR merged into `develop` recording the validation commands, observed results, a passing GitHub Actions run where the Neo4j integration test actually executed, and evidence that an overlay-only PR triggers `compose-checks.yml` without triggering image builds. Any `.work/` tracking file is removed before merge.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem

CI currently misses two classes of regressions that break the demo and tester workflow:

* `.github/workflows/backend-tests.yml` runs without a Neo4j instance and invokes two separate `pytest` commands (`tests` and `code-ingestion-pipeline/tests`) with `-v`. As a result, graph-backed chat citation and `commit_sha_mismatch` regressions are never caught in CI, and skipped integration tests pass silently.
* `.github/workflows/container-images.yml` only triggers on `backend/**`, `frontend/**`, `docker-compose.yml`, and its own workflow file, and performs no Compose configuration validation. Changes to `docker-compose.graph.yml`, `docker-compose.tester*.yml`, `run-tester.sh`, `run-tester.ps1`, or mounted tester scripts/configs can break Compose merges, bind-mount paths, or shell/PowerShell syntax without triggering any CI check.

#### Behaviour to preserve

* **Backend checks (`.github/workflows/backend-tests.yml`):** Continues running Python 3.12, `uv sync --locked`, `ruff check .`, `ruff format --check .`, `ty check`, both backend unit test suites, `compileall`, and the FastAPI `/api/health` startup check on `pull_request` and `push` to `develop` and `main`.
* **Container image builds & publishing (`.github/workflows/container-images.yml`):** Continues linting both Dockerfiles with `hadolint`, building `backend` and `frontend` images on PRs, and publishing + attesting images to GHCR on pushes to `develop`, `main`, and `v*` tags.
* **SBOM & legal notices (`.github/workflows/sbom.yml`):** Continues generating SPDX 3.0.1 SBOMs, checking BSI conformance and permissive licenses, uploading artifacts, and attesting on pushes to `develop` and `main`.
* **Other CI guards:** `.github/workflows/frontend-tests.yml` and `.github/workflows/work-files-guard.yml` remain unchanged.
* **Runtime & test scope:** No changes to application code, Compose files, tester scripts, or local developer commands; `backend/code-ingestion-pipeline/tests/test_neo4j_persistence.py` remains opt-in as left by #163.
* **Consumers:** All PRs and pushes targeting `develop` and `main`, release tags (`v*`), release managers promoting `develop` to `main`, and developers triggering manual runs via `workflow_dispatch`.

#### Scope

* **Owns:** `.github/workflows/backend-tests.yml` and `.github/workflows/compose-checks.yml` (new).
* **Design boundary:**
  * Keep all changes inside `.github/workflows/` (no new helper scripts under `scripts/`, avoiding ownership overlap with #165, and no edits to `.github/workflows/container-images.yml` or `.github/workflows/sbom.yml`).
  * Both workflows keep least-privilege `permissions: contents: read` and configure `concurrency` (cancel in-progress PR runs, preserving pushes to `develop`/`main`) and `workflow_dispatch`.
  * In `backend-tests.yml`, add a parallel `graph-integration` job that sets up `uv` and Python 3.12 (`uv sync --locked`) and invokes the final documented integration command recorded by #163 verbatim (never wrapping it with `continue-on-error` or duplicating Neo4j setup logic in YAML). If #163 places its command script outside `backend/`, add that path to `backend-tests.yml`'s `paths:` filter.
  * Keep `compose-checks.yml` fast and static (no Docker image builds or live Compose stack boots). Validate every supported Compose combination present on `develop` at implementation time (coordinating with #148 / PR #154, which replaces `docker-compose.tester.export.yml` with `docker-compose.tester.reference.yml` and `docker-compose.tester.remote.yml`):
    * Development: `docker-compose.yml`, and `docker-compose.yml` + `docker-compose.graph.yml` (with `GRAPH_RUN_DIR=/tmp`).
    * Tester: every supported combination of `docker-compose.tester.yml` with the tester overlays present on `develop` (e.g., pre-#148: `export`, `linux`; post-#148: `reference`, `linux` + `reference`, `remote`, `linux` + `remote`, supplying `REFERENCE_SOURCE=/tmp` where required).
    * Coverage guard: fail if any `docker-compose*.yml` file at the repository root is not included in at least one validated combination.
    * Bind-mount guard: parse `docker compose -f ... config --format json` with `python3` and assert that every bind-mount source resolving inside the repository root exists on disk.
    * Script checks: run `bash -n run-tester.sh`, `shellcheck -S warning run-tester.sh`, and a `pwsh -NoProfile` AST parse check on `run-tester.ps1`.
* **Out of scope:** Implementing or changing the integration test, fixture, or integration command (#163); unifying or running `test_neo4j_persistence.py` in CI; booting live Compose stacks in CI; modifying `.github/workflows/container-images.yml` or `.github/workflows/sbom.yml`; changing Compose overlays or tester launchers (#148, #160); documentation restructuring (#164); repository path moves (#165).

#### Depends on

* **Blocked by #163** (package 4 delivers the unified `uv run --locked pytest -ra` discovery and the self-contained Docker/Neo4j Catalog integration command consumed verbatim by CI; wait for #163 to merge into `develop` and record its final command here before starting).
* **Related (not a hard blocker):** #148 (PR #154 replaces `docker-compose.tester.export.yml` with `docker-compose.tester.reference.yml` and `docker-compose.tester.remote.yml`; match `compose-checks.yml`'s overlay matrix to whichever tester overlays are on `develop` when implementing).

#### Validation

1. **Local backend parity and integration check (from `backend/`):**

```bash
cd backend
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run --locked pytest -ra
```

   * Confirm `uv run --locked pytest -ra` collects both `tests/` and `code-ingestion-pipeline/tests/` and displays actionable skip reasons.
   * Run the exact integration command recorded by #163 with `REFERENCE_SOURCE` unset and Ollama stopped; confirm it imports the committed Catalog handoff into an isolated Neo4j container, passes both the `ProductResource.java:28` / `CategoryResource.java:17` citation check and `commit_sha_mismatch`, and cleans up its container.

2. **Local Compose, bind-mount, and tester-script checks (from repository root):**

```bash
# Development combinations
docker compose -f docker-compose.yml config -q
GRAPH_RUN_DIR=/tmp docker compose -f docker-compose.yml -f docker-compose.graph.yml config -q

# Tester combinations (run the combinations matching the overlays present on develop)
# Pre-#148:
REFERENCE_SOURCE=/tmp docker compose -f docker-compose.tester.yml -f docker-compose.tester.export.yml config -q
REFERENCE_SOURCE=/tmp docker compose -f docker-compose.tester.yml -f docker-compose.tester.linux.yml config -q
# Post-#148:
REFERENCE_SOURCE=/tmp docker compose -f docker-compose.tester.yml -f docker-compose.tester.reference.yml config -q
REFERENCE_SOURCE=/tmp docker compose -f docker-compose.tester.yml -f docker-compose.tester.linux.yml -f docker-compose.tester.reference.yml config -q
docker compose -f docker-compose.tester.yml -f docker-compose.tester.remote.yml config -q
docker compose -f docker-compose.tester.yml -f docker-compose.tester.linux.yml -f docker-compose.tester.remote.yml config -q

# Tester launcher syntax checks
bash -n run-tester.sh
shellcheck -S warning run-tester.sh
pwsh -NoProfile -Command '$t=$null;$e=$null;[System.Management.Automation.Language.Parser]::ParseFile("run-tester.ps1",[ref]$t,[ref]$e)|Out-Null;if($e.Count){$e|ForEach-Object{Write-Error $_.ToString()};exit 1}'
```

   * Confirm the bind-mount check detects a missing relative mount path (test negatively by pointing at a non-existent path temporarily and confirming a non-zero exit) and passes on the real files.

3. **Real CI verification on the PR targeting `develop`:**
   * Confirm `Backend checks` runs both the `Python 3.12` job (using `uv run --locked pytest -ra`) and the parallel `graph-integration` job. Inspect the `graph-integration` log to verify the Neo4j Catalog citation and `commit_sha_mismatch` checks actually ran and passed (not `0 passed` or skipped), and link the run in the PR description.
   * Confirm `graph-integration` fails red when the required check cannot run or fails (verify via a temporary negative commit on the PR branch—for example breaking the expected assertion or forcing a skip—observe the failed Actions run, then revert).
   * Confirm `Compose and tester checks` runs and passes on the PR (including `shellcheck -S warning` and `pwsh` parsing on `ubuntu-latest`).
   * Confirm `git diff origin/develop -- .github/workflows/container-images.yml .github/workflows/sbom.yml` produces no output.

4. **Overlay-only PR trigger verification (after merging into `develop`):**
   * Because GitHub evaluates `on.pull_request.paths` against the diff to `develop`, open a small throwaway draft PR targeting `develop` whose only diff is a comment line in a tester overlay (such as `docker-compose.tester.linux.yml`).
   * Confirm that `Compose and tester checks` triggers and passes while `Container images` and `SBOM and legal notices` do not trigger.
   * Link that GitHub Actions run on this issue and close the draft PR without merging.

#### Risk

Low – touches only CI workflow definitions (`.github/workflows/backend-tests.yml` and a new `.github/workflows/compose-checks.yml`), leaving runtime code, Compose files, image publishing, and SBOM workflows untouched.

#### Review focus

* Check that `backend-tests.yml` invokes #163's documented integration command verbatim without `continue-on-error` or duplicated Neo4j setup logic, and verify in the linked Actions log that the Neo4j Catalog test actually executed and passed (not skipped).
* Check that `compose-checks.yml` covers every root `docker-compose*.yml` file on `develop` (coordinated with #148), validates repo-relative bind mounts, runs `bash -n`, `shellcheck -S warning`, and `pwsh` AST parsing, and keeps `permissions: contents: read`.
* Confirm `.github/workflows/container-images.yml` and `.github/workflows/sbom.yml` have zero diff, and verify the linked overlay-only draft PR run shows `Compose and tester checks` triggering without triggering image builds.

## Current state

Status: in progress (Tasks 1–4 complete; PR #177 rebased onto `develop@1edaea0` after PR #174 merged, CI green except the expected `Work files guard` block on `.work/`)
Next step: Task 5 – run `python3 scripts/work_package.py finish`, copy its output into the PR #177 description, push the signed-off removal commit, and confirm all checks (including `Work files guard`) are green.
Blockers: none.

## Plan

Detailed plan: [`docs/superpowers/plans/2026-12-05-issue-167-ci-graph-integration-compose-checks.md`](../docs/superpowers/plans/2026-12-05-issue-167-ci-graph-integration-compose-checks.md) (spec: [`docs/superpowers/specs/2026-12-05-issue-167-ci-graph-integration-compose-checks-design.md`](../docs/superpowers/specs/2026-12-05-issue-167-ci-graph-integration-compose-checks-design.md))

- [x] 1. Stack branch `167` onto `163-4-refactor-organise-test-discovery-and-verify-cata` (`bd6e037`) and verify #163 local backend + Neo4j integration baseline
- [x] 2. Update `.github/workflows/backend-tests.yml` (`workflow_dispatch`, PR-only `concurrency`, unified `uv run --locked pytest -ra`, consistent `uv run --locked` flags, `timeout-minutes`, and parallel `graph-integration` job) and validate locally
- [x] 3. Create `.github/workflows/compose-checks.yml` (parallel `compose-config` inline Python validator + `tester-scripts` Bash/ShellCheck/PowerShell AST checks) and verify positive + negative local checks
- [x] 4. Push stacked branch, open Draft PR targeting `develop`, verify green runs + temporary red `graph-integration` negative test (then reset `--force-with-lease` for clean history)
- [x] 5. Rebase onto `develop` after PR #174 merges, verify clean diff + green CI, run `work_package.py finish`, and mark PR ready for review
- [ ] 6. Post-merge: run throwaway overlay-only Draft PR check (`docker-compose.tester.linux.yml`), link Actions run on issue #167, and close without merging

## Decisions

- 2026-12-05 – Stack `167-run-graph-integration-and-compose-deployment-checks-in-ci` onto `163-4-refactor-organise-test-discovery-and-verify-cata` (`bd6e037`, PR #174) during implementation and testing, then rebase onto `develop` once PR #174 merges. Why: PR #174 is still open and delivers unified `testpaths` and `backend/scripts/verify_catalog_neo4j.py` (`uv run --locked python scripts/verify_catalog_neo4j.py`, already covered by `backend/**`). Rejected waiting idle or splitting `compose-checks.yml` first.
- 2026-12-05 – Use `uv run --locked` consistently across all commands in `.github/workflows/backend-tests.yml`, add PR-only `concurrency` (`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`), and add `timeout-minutes` (`10` for `test`, `15` for `graph-integration`). Why: aligns with `Documentation/development/testing.md`, prevents hung Neo4j image pulls from stalling runners, and preserves push runs on `develop`/`main`.
- 2026-12-05 – Implement `.github/workflows/compose-checks.yml` with a single inline `python3` validator in parallel job `compose-config` (plus parallel job `tester-scripts`, each `timeout-minutes: 5`), validating the 6 post-#148 Compose combinations plus `docker-compose.yml` with `--env-file .env.example`, guarding both `docker-compose*.yml` and `docker-compose*.yaml`, asserting non-vacuous repo-relative bind-mount checks, and hardening `pwsh` AST parsing with `$ErrorActionPreference="Stop"` and `(Resolve-Path "run-tester.ps1").Path`. Why: honors the strict `.github/workflows/` boundary (no new files under `scripts/`), ensures `.env.example` trigger runs actually parse `.env.example`, separates Compose vs. launcher failures in GitHub PR checks, and avoids duplicated matrix lists. Rejected helper scripts in `scripts/`, pure Bash+`jq` loops, and single-job layout.
- 2026-12-05 – Verify green CI and the temporary negative `graph-integration` failure on a Draft PR targeting `develop` from the stacked branch, then clean up the negative commit with `git reset --hard HEAD~1` and `git push --force-with-lease`. Why: brand-new workflows cannot be triggered via `workflow_dispatch` before reaching the default branch, and resetting the temporary commit keeps branch history clean. Rejected `git revert` cluttering history.
- 2026-12-07 – Run the temporary negative `graph-integration` check directly on ready-for-review PR #177 instead of switching it back to Draft. Why: developer's choice; the red commit was short-lived and reset immediately. Rejected toggling PR #177 back to Draft.

## Validation log

- 2026-12-05 – repo root: `git rebase 163-4-refactor-organise-test-discovery-and-verify-cata` – passed (`HEAD` `0655783` stacked cleanly on `bd6e037`; `backend/scripts/verify_catalog_neo4j.py` and unified `testpaths` present).
- 2026-12-05 – `backend/`: `uv sync --locked && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked ty check && uv run --locked pytest -ra` – passed (`ruff` 0 errors, 84 files formatted, `ty` 0 errors, `pytest -ra` collected 305 items across `tests/` and `code-ingestion-pipeline/tests/`: 275 passed, 30 skipped with actionable skip reasons, 0 failed).
- 2026-12-05 – `backend/`: `uv run --locked python scripts/verify_catalog_neo4j.py` (with `REFERENCE_SOURCE` unset, live Docker `neo4j:2026.10.2`, `MockLlmProvider`, no Ollama) – passed (`3 passed in 3.02s`, `Verified 3 Catalog Neo4j integration tests with 0 skips.`); `docker ps -a --filter name=sunsettracker-catalog-verify-` showed 0 leftover containers.
- 2026-12-05 – repo root: PyYAML structure validation of `.github/workflows/backend-tests.yml` – failed RED before edit (`missing workflow_dispatch`), then passed GREEN after edit (`workflow_dispatch`, `permissions: contents: read`, PR-only `concurrency`, parallel `test` + `graph-integration`, `timeout-minutes` 10/15, no `continue-on-error`, unified `uv run --locked pytest -ra`, verbatim `uv run --locked python scripts/verify_catalog_neo4j.py`).
- 2026-12-05 – `backend/`: `uv run --locked python -m compileall -q app shared_contracts code-ingestion-pipeline/src` and FastAPI `TestClient(app).get('/api/health')` – passed (200 OK).
- 2026-12-05 – repo root: PyYAML structure validation of `.github/workflows/compose-checks.yml` – failed RED before creation (`FileNotFoundError`), then passed GREEN after creation (`workflow_dispatch`, `permissions: contents: read`, PR-only `concurrency`, parallel `compose-config` + `tester-scripts`, `timeout-minutes: 5`, hardened `pwsh` AST command).
- 2026-12-05 – repo root: executed extracted inline `compose-config` validator from `.github/workflows/compose-checks.yml` – positive run passed (`dev`, `dev+env-example`, `dev+graph`, `tester+reference`, `tester+linux+reference`, `tester+remote`, `tester+linux+remote`; 3 repo-relative bind mounts verified: `backend/code-ingestion-pipeline/config/github_known_hosts`, `backend/code-ingestion-pipeline/config/reference-source.yaml`, `backend/code-ingestion-pipeline/tester_ingest.py`); all 4 negative checks exited 1 as expected (uncovered `docker-compose.dummy.yml`, uncovered `docker-compose.dummy.yaml`, missing bind mount `tester_ingest_MISSING.py`, malformed `.env.example`), followed by restored clean positive pass.
- 2026-12-05 – repo root: `bash -n run-tester.sh` and `git diff origin/develop -- .github/workflows/container-images.yml .github/workflows/sbom.yml .github/workflows/frontend-tests.yml .github/workflows/work-files-guard.yml scripts/` – passed (exit 0, zero diff; `shellcheck` and `pwsh` are not installed locally on macOS and will be verified on `ubuntu-latest` in Task 4).
- 2026-12-05 – `backend/` (Step 5 local checks): `uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked ty check && uv run --locked pytest -ra && uv run --locked pytest tests -v && cd code-ingestion-pipeline && uv run --locked --project .. pytest tests -v` – passed (`ruff` 0 errors, 84 files formatted, `ty` 0 errors; unified `pytest -ra`: 275 passed, 30 skipped; `tests`: 130 passed, 14 skipped; `code-ingestion-pipeline/tests`: 145 passed, 16 skipped).
- 2026-12-05 – repo root (Step 5 local checks): `python3 -m unittest discover -s scripts/sbom -p 'test_*.py'` (2 passed) and `python3 -m unittest discover -s scripts -p 'test_*.py'` (25 passed).
- 2026-12-05 – `frontend/` (Step 5 local checks): `npm run lint && npm run typecheck && npm test && npm run build` – passed (`eslint` 0 errors, `tsc --noEmit` 0 errors, Vitest 12 files / 46 passed, `vite build` exit 0 in 772ms).
- 2026-12-05 – whole-branch review (`bd6e037..33354fd`, fresh `pro` reviewer subagent): 0 Critical, 0 Important, 4 Minor (deferred/tracked).
- 2026-12-05 – code review (`06557834..a72c2f3b`, Senior Code Reviewer subagent): 0 Critical, 0 Important, 3 Minor; applied all 3 minor polish fixes in `.github/workflows/compose-checks.yml` (`[Console]::Error.WriteLine` in `pwsh` parse loop, symlink-aware `find_repo_relative` bind-mount guard rejecting broken/escaping repo-local symlinks, and `p.is_file() or p.is_symlink()` in Compose root coverage).
- 2026-12-05 – repo root: re-verified `.github/workflows/compose-checks.yml` (PyYAML structure, `ruff check` on extracted Python script, `bash -n run-tester.sh`, positive run across all 7 Compose combinations + 3 repo-relative bind mounts, valid internal symlink positive edge case, and 5 negative cases: dangling root Compose symlink, broken escaping repo-local bind-mount symlink, existing escaping repo-local bind-mount symlink, missing bind mount, malformed `.env.example`) – passed (`pwsh` and `shellcheck` absent on macOS; to be verified on `ubuntu-latest` in Task 4).
- 2026-12-07 – GitHub Actions on PR #177 at `d30e7cd` (rebased onto `develop@1edaea0`): `Backend checks` run 47794480148 – passed (`Python 3.12` and `Graph integration`; Graph integration log: `3 passed in 2.70s`, `Verified 3 Catalog Neo4j integration tests with 0 skips.`); `Compose and tester checks` run 47794480092 – passed (`Compose configuration and bind mounts`, plus `Tester launcher scripts` with `run-tester.sh` bash/ShellCheck and `run-tester.ps1` `pwsh` AST steps green on `ubuntu-latest`); `Work files guard` run 47794480178 – failed as expected because `.work/` is still present on a ready-for-review PR (resolved in Task 5).
- 2026-12-07 – negative CI check: temporary signed-off commit `716717b` adding `@pytest.mark.skip` to `test_chat_streams_commit_sha_mismatch_before_calling_model` – `Backend checks` run 47795913502 (https://github.com/amosproj/amos2026ws01-legacy-migrator/actions/runs/47795913502) failed RED as expected (`Graph integration`: `2 passed, 1 skipped`, `Error: 1 required Catalog Neo4j test(s) were skipped.`, exit code 1; `Python 3.12` stayed green); then `git reset --hard d30e7cd` and `git push --force-with-lease` restored clean branch history (`origin` back at `d30e7cd`).
- 2026-12-07 – repo root: `git diff origin/develop -- .github/workflows/container-images.yml .github/workflows/sbom.yml .github/workflows/frontend-tests.yml .github/workflows/work-files-guard.yml` – passed (no output).
- 2026-12-07 – repo root: `git merge-base --is-ancestor 1edaea0 HEAD` (branch rebased onto `develop@1edaea0`, the PR #174 merge) – passed; PR #177 targets `develop` and is ready for review; all non-guard checks green at `d30e7cd` (see Task 4 entries); `python3 scripts/work_package.py finish --force` run to remove `.work/` (`--force` only because Task 6 is post-merge by design).

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
