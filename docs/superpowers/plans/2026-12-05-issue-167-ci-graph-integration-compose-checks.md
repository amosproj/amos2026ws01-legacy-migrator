# Issue #167: Run Graph Integration and Compose Deployment Checks in CI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the #163 Catalog Neo4j integration test and unified backend pytest discovery in `.github/workflows/backend-tests.yml`, and add fast static Compose, bind-mount, `.env.example`, and tester-launcher validation in a new `.github/workflows/compose-checks.yml`.

**Architecture:** Keep all CI logic strictly inside two GitHub Actions workflows (`.github/workflows/backend-tests.yml` and `.github/workflows/compose-checks.yml`) with zero edits to `container-images.yml`, `sbom.yml`, `scripts/`, or application code. `backend-tests.yml` runs two parallel jobs (`test` and `graph-integration`), invoking #163's `backend/scripts/verify_catalog_neo4j.py` verbatim; `compose-checks.yml` runs two parallel jobs (`compose-config` via a single inline `python3` validator and `tester-scripts` via `bash`, `shellcheck`, and `pwsh`).

**Tech Stack:** GitHub Actions YAML, `uv` + Python 3.12, Docker Compose v2 (`docker compose config`), Python 3 stdlib (`json`, `os`, `pathlib`, `subprocess`), Bash, `shellcheck`, PowerShell 7 (`pwsh`).

**Spec:** [2026-12-05-issue-167-ci-graph-integration-compose-checks-design.md](../specs/2026-12-05-issue-167-ci-graph-integration-compose-checks-design.md)

## Global Constraints

- Only modify `.github/workflows/backend-tests.yml` and create `.github/workflows/compose-checks.yml` for the shipped feature (do not add files under `scripts/`, and keep zero diff on `.github/workflows/container-images.yml`, `.github/workflows/sbom.yml`, `.github/workflows/frontend-tests.yml`, `.github/workflows/work-files-guard.yml`, Compose files, tester scripts, and application code).
- Both workflows use `permissions: contents: read`, enable `workflow_dispatch`, and configure PR-only concurrency cancellation:
  - `group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}`
  - `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`
- `graph-integration` invokes `uv run --locked python scripts/verify_catalog_neo4j.py` verbatim from `backend/`, with no `continue-on-error` and no duplicated Neo4j setup in YAML, running without private reference repos, GitHub credentials, or Ollama.
- Every commit uses a tagged commit subject and `-s` sign-off (`git commit -s`), and `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md` is updated with `Current state`, `Decisions`, and `Validation log` after each completed step before ticking the corresponding plan item.
- `test_neo4j_persistence.py` remains opt-in (do not invoke it in CI).

## Review Focus

- **Silent 0-test or skipped Neo4j check in `graph-integration`**: `backend-tests.yml` must not set `continue-on-error` or inject `PYTEST_ADDOPTS`, and must exit non-zero when `test_catalog_handoff_chat.py` fails or skips — pinned in Task 2 (YAML inspection) and Task 4 (temporary negative commit on Draft PR verifying red `Graph integration` run).
- **Uncovered root Compose file (`.yml` or `.yaml`)**: Adding any root `docker-compose*.yml` or `docker-compose*.yaml` omitted from the matrix must fail `compose-config` — pinned in Task 3 negative verification (temporary untracked `.yml` and `.yaml` files).
- **Broken repo-relative bind mount or vacuous 0-mount pass**: A relative bind mount pointing to a missing host file must fail, and a Docker Compose JSON format change yielding 0 verified repo-relative mounts must also fail loudly — pinned in Task 3 negative verification (temporary broken mount path) and `assert checked_repo_mounts` inside the inline validator.
- **Malformed `.env.example` syntax**: Editing `.env.example` triggers `compose-checks.yml`; including `docker-compose.yml` with `--env-file .env.example` ensures invalid syntax fails CI instead of running a no-op — pinned in Task 3 (both positive run and temporary negative test on `.env.example`).
- **PowerShell AST parse relative-path resolution / silent non-terminating error, and `shellcheck -S warning` on `ubuntu-latest`**: `pwsh` must set `$ErrorActionPreference = "Stop"` and pass `(Resolve-Path "run-tester.ps1").Path` to `ParseFile`, and both `shellcheck` and `pwsh` (absent on local macOS) must be confirmed green on real `ubuntu-latest` CI — pinned in Task 3 (YAML check + `bash -n`) and Task 4 (GitHub Actions `Tester launcher scripts` log inspection).

---

## File Structure

- Modify: `.github/workflows/backend-tests.yml` — updates `Backend checks` with `workflow_dispatch`, PR-only `concurrency`, unified `uv run --locked pytest -ra`, consistent `uv run --locked` flags, `timeout-minutes`, and parallel `graph-integration` job.
- Create: `.github/workflows/compose-checks.yml` — adds `Compose and tester checks` with parallel `compose-config` (inline Python validator for coverage, `config -q`, `--env-file .env.example`, and JSON bind-mount verification) and `tester-scripts` (`bash -n`, `shellcheck -S warning`, `pwsh` AST parse).
- Track (branch-local, removed via `work_package.py finish` before PR ready-for-review): `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md`.

---

### Task 1: Stack branch `167` onto `163` and verify #163 baseline parity locally

**Files:**
- Modify: `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md`

**Interfaces:**
- Consumes: branch `163-4-refactor-organise-test-discovery-and-verify-cata` (`bd6e037`) delivering unified `testpaths = ["tests", "code-ingestion-pipeline/tests"]` in `backend/pyproject.toml` and `backend/scripts/verify_catalog_neo4j.py`.
- Produces: branch `167-run-graph-integration-and-compose-deployment-checks-in-ci` rebased onto `bd6e037` with verified local baseline parity.

- [ ] **Step 1: Commit any uncommitted planning/tracking updates and rebase branch `167` onto branch `163`**

```bash
git status
# If .work/ or docs/superpowers/ have uncommitted planning updates, commit them first:
git add .work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md docs/superpowers/
git commit -s -m "docs: add implementation plan for CI graph integration and Compose checks (#167)"
git rebase 163-4-refactor-organise-test-discovery-and-verify-cata
git log -n 5 --oneline
```

Expected: `HEAD` sits cleanly on top of `bd6e037` (`chore: remove work package tracking file (#163)`), and both `backend/scripts/verify_catalog_neo4j.py` and unified `testpaths` in `backend/pyproject.toml` exist on disk.

- [ ] **Step 2: Run full backend static and unified unit test baseline from `backend/`**

```bash
cd backend
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -ra
```

Expected: 0 lint/format/typecheck errors; `pytest -ra` collects both `tests/` and `code-ingestion-pipeline/tests/` (~305 collected, 0 failed) with actionable skip reasons printed.

- [ ] **Step 3: Run #163's Neo4j Catalog integration command verbatim from `backend/`**

Run with `REFERENCE_SOURCE` unset (Docker daemon running; Ollama stopped or ignored by the script's stripped env):

```bash
cd backend
env -u REFERENCE_SOURCE uv run --locked python scripts/verify_catalog_neo4j.py
docker ps -a --filter name=sunsettracker-catalog-verify-
```

Expected: exits 0, prints `Verified 3 Catalog Neo4j integration tests with 0 skips.`, confirms `ProductResource.java:28` / `CategoryResource.java:17` citations and `commit_sha_mismatch`, and `docker ps -a` shows 0 leftover `sunsettracker-catalog-verify-*` containers.

- [ ] **Step 4: Update `.work/167-...md` validation log and current state**

Append exact Step 2 and Step 3 results to `## Validation log`, tick Step 1 in `## Plan`, and rewrite `## Current state`.

---

### Task 2: Update `.github/workflows/backend-tests.yml`

**Files:**
- Modify: `.github/workflows/backend-tests.yml:1-71`
- Modify: `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md`

**Interfaces:**
- Consumes: `backend/pyproject.toml` unified `testpaths`, `backend/scripts/verify_catalog_neo4j.py` (from Task 1).
- Produces: `.github/workflows/backend-tests.yml` (`Backend checks`) with parallel jobs `test` (`Python 3.12`) and `graph-integration` (`Graph integration`).

- [ ] **Step 1: Update `.github/workflows/backend-tests.yml`**

Edit `.github/workflows/backend-tests.yml` to contain these exact specifications:
- Keep `name: Backend checks`, `on.push` / `on.pull_request` for branches `[main, develop]` and paths `["backend/**", ".github/workflows/backend-tests.yml"]`, `permissions: contents: read`, and `defaults.run.working-directory: backend`.
- Add `workflow_dispatch:` under `on:`.
- Add top-level `concurrency`:
  ```yaml
  concurrency:
    group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
    cancel-in-progress: ${{ github.event_name == 'pull_request' }}
  ```
- Update `jobs.test`:
  - Keep `name: Python 3.12`, `runs-on: ubuntu-latest`, add `timeout-minutes: 10`.
  - Keep `actions/checkout@v4`, `astral-sh/setup-uv@v6` (`enable-cache: true`, `cache-dependency-glob: "backend/uv.lock"`), `uv python install 3.12`, `uv sync --locked`.
  - Update existing commands to use `uv run --locked`:
    - `uv run --locked ruff check .` and `uv run --locked ruff format --check .`
    - `uv run --locked ty check`
    - Replace the two separate `pytest` steps with one step `Run backend unit tests`: `uv run --locked pytest -ra`
    - `uv run --locked python -m compileall -q app shared_contracts code-ingestion-pipeline/src` and `uv run --locked python -c "..."` (`/api/health` startup check).
- Add parallel `jobs.graph-integration` (no `needs:`):
  - `name: Graph integration`, `runs-on: ubuntu-latest`, `timeout-minutes: 15`.
  - Steps: `actions/checkout@v4`, `astral-sh/setup-uv@v6` (`enable-cache: true`, `cache-dependency-glob: "backend/uv.lock"`), `uv python install 3.12`, `uv sync --locked`, and step `Run Catalog Neo4j integration verification` executing `uv run --locked python scripts/verify_catalog_neo4j.py` (no `continue-on-error`, no duplicated Neo4j setup).

- [ ] **Step 2: Validate `.github/workflows/backend-tests.yml` structure and constraints**

Run from repository root:

```bash
python3 - <<'PY'
from pathlib import Path
import yaml

raw = Path(".github/workflows/backend-tests.yml").read_text(encoding="utf-8")
wf = yaml.safe_load(raw)
on_cfg = wf.get("on", wf.get(True))
assert "workflow_dispatch" in on_cfg
assert wf["permissions"] == {"contents": "read"}
assert wf["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
assert set(wf["jobs"]) == {"test", "graph-integration"}
assert "needs" not in wf["jobs"]["graph-integration"]
assert wf["jobs"]["test"]["timeout-minutes"] == 10
assert wf["jobs"]["graph-integration"]["timeout-minutes"] == 15
assert "continue-on-error" not in raw
test_runs = [s.get("run", "") for s in wf["jobs"]["test"]["steps"] if "run" in s]
assert any("uv run --locked pytest -ra" in r for r in test_runs)
assert not any("pytest tests -v" in r for r in test_runs)
gi_runs = [s.get("run", "") for s in wf["jobs"]["graph-integration"]["steps"] if "run" in s]
assert gi_runs[-1].strip() == "uv run --locked python scripts/verify_catalog_neo4j.py"
print("backend-tests.yml validation PASSED")
PY
```

Expected: `backend-tests.yml validation PASSED`. (If PyYAML is not in system `python3`, run with `backend/.venv/bin/python` via `uv --project backend run --locked python - <<'PY' ...`.)

- [ ] **Step 3: Verify compileall and `/api/health` startup check locally from `backend/`**

```bash
cd backend
uv run --locked python -m compileall -q app shared_contracts code-ingestion-pipeline/src
uv run --locked python -c "
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    r = client.get('/api/health')
    assert r.status_code == 200, r.text
"
```

Expected: exits 0 with no output.

- [ ] **Step 4: Update `.work/167-...md` and commit**

Append validation entries, tick Step 2, rewrite `## Current state`, and commit:

```bash
git add .github/workflows/backend-tests.yml .work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md
git commit -s -m "ci: add Catalog Neo4j integration job and unified pytest discovery (#167)"
```

---

### Task 3: Create `.github/workflows/compose-checks.yml` and run positive + negative local checks

**Files:**
- Create: `.github/workflows/compose-checks.yml`
- Modify: `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md`

**Interfaces:**
- Consumes: root Compose files (`docker-compose.yml`, `docker-compose.graph.yml`, `docker-compose.tester.yml`, `docker-compose.tester.linux.yml`, `docker-compose.tester.reference.yml`, `docker-compose.tester.remote.yml`), `.env.example`, `run-tester.sh`, `run-tester.ps1`, and mounted files under `backend/code-ingestion-pipeline/`.
- Produces: `.github/workflows/compose-checks.yml` (`Compose and tester checks`) with parallel jobs `compose-config` and `tester-scripts`.

- [ ] **Step 1: Create `.github/workflows/compose-checks.yml`**

Create `.github/workflows/compose-checks.yml` with these exact specifications:
- `name: Compose and tester checks`
- `on:`:
  - `push:` and `pull_request:` on branches `[develop, main]` with `paths:`:
    - `docker-compose*.yml`
    - `docker-compose*.yaml`
    - `run-tester.sh`
    - `run-tester.ps1`
    - `.env.example`
    - `backend/code-ingestion-pipeline/tester_ingest.py`
    - `backend/code-ingestion-pipeline/config/**`
    - `.github/workflows/compose-checks.yml`
  - `workflow_dispatch:`
- `concurrency:` matching `backend-tests.yml` (PR-only cancellation).
- `permissions: contents: read`.
- Job 1 — `compose-config`:
  - `name: Compose configuration and bind mounts`, `runs-on: ubuntu-latest`, `timeout-minutes: 5`.
  - Steps:
    1. `actions/checkout@v4`
    2. `Validate Compose coverage, configurations, and bind mounts` running an inline `python3 - <<'PY'` script that:
       - Defines `COMBINATIONS` once as a tuple of `(label, files, env_overrides, env_file)` for all 7 configurations:
         1. `("dev", ("docker-compose.yml",), {}, None)`
         2. `("dev+env-example", ("docker-compose.yml",), {}, ".env.example")`
         3. `("dev+graph", ("docker-compose.yml", "docker-compose.graph.yml"), {"GRAPH_RUN_DIR": "/tmp"}, None)`
         4. `("tester+reference", ("docker-compose.tester.yml", "docker-compose.tester.reference.yml"), {"REFERENCE_SOURCE": "/tmp"}, None)`
         5. `("tester+linux+reference", ("docker-compose.tester.yml", "docker-compose.tester.linux.yml", "docker-compose.tester.reference.yml"), {"REFERENCE_SOURCE": "/tmp"}, None)`
         6. `("tester+remote", ("docker-compose.tester.yml", "docker-compose.tester.remote.yml"), {}, None)`
         7. `("tester+linux+remote", ("docker-compose.tester.yml", "docker-compose.tester.linux.yml", "docker-compose.tester.remote.yml"), {}, None)`
       - Discovers `root_compose_files = {p.name for pattern in ("docker-compose*.yml", "docker-compose*.yaml") for p in repo_root.glob(pattern)}` and `covered_files = {f for _, files, _, _ in COMBINATIONS for f in files}`.
       - Fails non-zero with an actionable message if `root_compose_files - covered_files` (uncovered root Compose files) or `covered_files - root_compose_files` (missing listed Compose files) is non-empty.
       - For each combination:
         - If `env_file` is set, asserts `(repo_root / env_file).is_file()` and passes `--env-file <env_file>`.
         - Runs `docker compose [--env-file ...] -f ... config -q` with merged `os.environ | env_overrides` (fails non-zero with stderr if Compose rejects the config).
         - Runs `docker compose [--env-file ...] -f ... config --format json` and parses JSON.
         - Iterates over every service's `volumes` where `isinstance(vol, dict) and vol.get("type") == "bind"`, resolves `source = (repo_root / Path(vol["source"])).resolve(strict=False)`, and whenever `source.is_relative_to(repo_root)`: asserts `source.exists()` (failing with combination label, service name, and missing path if absent) and records `source.relative_to(repo_root)` in `verified_repo_mounts`.
       - Asserts `verified_repo_mounts` is non-empty (prevents a silent vacuous pass if Compose JSON structure changes) and prints the sorted list of verified repo-relative bind mounts.
- Job 2 — `tester-scripts`:
  - `name: Tester launcher scripts`, `runs-on: ubuntu-latest`, `timeout-minutes: 5`.
  - Steps:
    1. `actions/checkout@v4`
    2. `Validate run-tester.sh`:
       ```bash
       bash -n run-tester.sh
       shellcheck -S warning run-tester.sh
       ```
    3. `Validate run-tester.ps1`:
       ```bash
       pwsh -NoProfile -Command '$ErrorActionPreference="Stop"; $t=$null; $e=$null; [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path "run-tester.ps1").Path,[ref]$t,[ref]$e)|Out-Null; if($e.Count){$e|ForEach-Object{Write-Error $_.ToString()};exit 1}'
       ```

- [ ] **Step 2: Validate `.github/workflows/compose-checks.yml` YAML and execute its exact inline validator locally (positive check)**

Run from repository root (using `uv --project backend run --locked python` for PyYAML parsing, executing the exact inline script extracted from `compose-checks.yml`):

```bash
uv --project backend run --locked python - <<'PY'
from pathlib import Path
import subprocess, yaml

wf = yaml.safe_load(Path(".github/workflows/compose-checks.yml").read_text(encoding="utf-8"))
on_cfg = wf.get("on", wf.get(True))
assert "workflow_dispatch" in on_cfg
assert wf["permissions"] == {"contents": "read"}
assert wf["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
assert set(wf["jobs"]) == {"compose-config", "tester-scripts"}
run_script = wf["jobs"]["compose-config"]["steps"][1]["run"]
subprocess.run(["bash", "-euo", "pipefail", "-c", run_script], check=True)
PY
```

Expected: exits 0, validates all 7 combinations, prints the 3 verified repo-relative bind mounts (`backend/code-ingestion-pipeline/config/github_known_hosts`, `backend/code-ingestion-pipeline/config/reference-source.yaml`, `backend/code-ingestion-pipeline/tester_ingest.py`).

- [ ] **Step 3: Run negative local checks (coverage guard, bind-mount guard, `.env.example`)**

Execute all three negative checks from repository root, ensuring cleanup in every case:

1. **Coverage guard (`.yml` and `.yaml`)**: create temporary `docker-compose.dummy.yml`, run the extracted validator script, confirm non-zero exit mentioning `docker-compose.dummy.yml`, remove it; repeat for `docker-compose.dummy.yaml`.
2. **Bind-mount guard**: temporarily replace `tester_ingest.py` with `tester_ingest_MISSING.py` in `docker-compose.tester.yml`, run the extracted validator script, confirm non-zero exit naming the missing bind mount, then immediately `git checkout -- docker-compose.tester.yml`.
3. **`.env.example` check**: temporarily append an unterminated quote (`BACKEND_PORT="unterminated`) to `.env.example`, run the extracted validator script, confirm non-zero exit, then immediately `git checkout -- .env.example`.
4. **Re-run Step 2 positive check** and confirm `git status` shows no stray modifications to Compose files or `.env.example`.

- [ ] **Step 4: Run local Bash syntax check and verify zero diff on untouched workflows**

```bash
bash -n run-tester.sh
git diff origin/develop -- .github/workflows/container-images.yml .github/workflows/sbom.yml .github/workflows/frontend-tests.yml .github/workflows/work-files-guard.yml scripts/
```

Expected: `bash -n` exits 0; `git diff` prints nothing. (Note: `shellcheck -S warning` and `pwsh` AST parsing are absent locally and verified on `ubuntu-latest` in Task 4.)

- [ ] **Step 5: Update `.work/167-...md` and commit**

Append all positive and negative validation runs, tick Step 3, rewrite `## Current state`, and commit:

```bash
git add .github/workflows/compose-checks.yml .work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md
git commit -s -m "ci: add Compose, bind-mount, and tester launcher checks workflow (#167)"
```

---

### Task 4: Verify real GitHub Actions runs (green + negative red `graph-integration`) on Draft PR

**Files:**
- Modify: `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md`

**Interfaces:**
- Consumes: `.github/workflows/backend-tests.yml` (Task 2) and `.github/workflows/compose-checks.yml` (Task 3) on stacked branch `167`.
- Produces: Observed green GitHub Actions runs for `Backend checks` (`Python 3.12` + `Graph integration`) and `Compose and tester checks` (`Compose configuration and bind mounts` + `Tester launcher scripts`), plus an observed red `Graph integration` negative-test run URL, with clean restored history.

- [ ] **Step 1: Push stacked `167` branch and open a Draft PR targeting `develop`**

```bash
git push --force-with-lease -u origin 167-run-graph-integration-and-compose-deployment-checks-in-ci
```

Open a **Draft PR** targeting `develop` (title: `5 - Refactor: Run graph integration and Compose deployment checks in CI`).

- [ ] **Step 2: Inspect green GitHub Actions runs on the Draft PR**

Wait for workflows to finish and inspect logs:
- `Backend checks` -> `Python 3.12`: confirm unified `uv run --locked pytest -ra` runs both suites with visible skip reasons and passes.
- `Backend checks` -> `Graph integration`: confirm `uv run --locked python scripts/verify_catalog_neo4j.py` ran in parallel, imported the Catalog handoff into Neo4j, executed and passed all 3 tests with 0 skips (NOT skipped or `0 passed`), and cleaned up its container.
- `Compose and tester checks` -> `Compose configuration and bind mounts`: confirm all 7 combinations and 3 repo-relative bind mounts passed.
- `Compose and tester checks` -> `Tester launcher scripts`: confirm `bash -n`, `shellcheck -S warning`, and `pwsh` AST parsing all ran and passed on `ubuntu-latest`.

Record the run URLs.

- [ ] **Step 3: Execute temporary negative commit to prove `graph-integration` fails RED**

Make a temporary 1-line commit on branch `167` that forces `test_chat_returns_catalog_route_citations_and_passes_excerpts_to_provider` in `backend/tests/integration/test_catalog_handoff_chat.py` to skip or fail (e.g., `@pytest.mark.skip(reason="temporary CI negative test")`), commit with `git commit -s -m "test: temporary negative check for graph-integration CI"`, and push:

```bash
git push origin 167-run-graph-integration-and-compose-deployment-checks-in-ci
```

Wait for `Backend checks` -> `Graph integration` to finish and confirm it **fails RED** (non-zero exit from `verify_catalog_neo4j.py` catching the skipped/failed required test). Record the failed run URL.

- [ ] **Step 4: Drop temporary negative commit cleanly and confirm green CI returns**

```bash
git reset --hard HEAD~1
git push --force-with-lease origin 167-run-graph-integration-and-compose-deployment-checks-in-ci
```

Wait for `Backend checks` and `Compose and tester checks` to turn green again. Record all observed run URLs in `.work/167-...md`, tick Step 4, rewrite `## Current state`, and commit `.work/167-...md`.

---

### Task 5: Rebase onto `develop` after PR #174 merges and finalize PR

**Files:**
- Modify: `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md` (removed by `work_package.py finish`)

**Interfaces:**
- Consumes: merged PR #174 on `origin/develop`.
- Produces: clean PR targeting `develop` ready for review with all CI checks passing and no `.work/` files.

- [ ] **Step 1: Wait for PR #174 to merge into `develop`, then rebase `167` onto `origin/develop`**

```bash
git fetch origin
git rebase --onto origin/develop 163-4-refactor-organise-test-discovery-and-verify-cata
git log --oneline origin/develop..HEAD
```

Expected: only #167's commits appear above `origin/develop`.

- [ ] **Step 2: Verify strict scope boundaries against `origin/develop`**

```bash
git diff --stat origin/develop
git diff origin/develop -- .github/workflows/container-images.yml .github/workflows/sbom.yml .github/workflows/frontend-tests.yml .github/workflows/work-files-guard.yml scripts/
```

Expected: zero diff on untouched workflows and `scripts/`. Confirm with the developer whether `docs/superpowers/` spec/plan files should stay or be dropped so the final PR diff touches only `.github/workflows/backend-tests.yml` and `.github/workflows/compose-checks.yml`.

- [ ] **Step 3: Push rebased branch and verify final green CI on the clean diff**

```bash
git push --force-with-lease origin 167-run-graph-integration-and-compose-deployment-checks-in-ci
```

Confirm `Backend checks` (`Python 3.12` + `Graph integration`) and `Compose and tester checks` (`Compose configuration and bind mounts` + `Tester launcher scripts`) pass on the rebased commit, and record the final run URLs in `.work/167-...md`.

- [ ] **Step 4: Run `work_package.py finish`, update PR description, and mark ready for review**

Tick all completed pre-merge plan items (note Step 6 is post-merge, so either mark it explicitly as post-merge or pass `--force` if unchecked):

```bash
python3 scripts/work_package.py finish --dry-run
python3 scripts/work_package.py finish
git push origin 167-run-graph-integration-and-compose-deployment-checks-in-ci
```

Paste the printed `Decisions`, `Validation log` (including green + red Actions run URLs), and `Noticed, out of scope` into the PR description, verify `Work files guard` passes green, and mark the PR ready for review.

---

### Task 6: Post-merge overlay-only Draft PR trigger verification

**Files:**
- Temporary throwaway branch (never merged): `docker-compose.tester.linux.yml`

**Interfaces:**
- Consumes: merged #167 on `origin/develop`.
- Produces: GitHub Actions run URL linked on issue #167 proving an overlay-only PR triggers `Compose and tester checks` without triggering `Container images` or `SBOM and legal notices`.

- [ ] **Step 1: Open throwaway overlay-only Draft PR targeting `develop`**

After #167 is merged into `develop`:

```bash
git fetch origin
git checkout -b verify/167-overlay-only-trigger origin/develop
printf '\n# temporary trigger check for #167\n' >> docker-compose.tester.linux.yml
git add docker-compose.tester.linux.yml
git commit -s -m "chore: temporary overlay-only trigger check (#167)"
git push -u origin verify/167-overlay-only-trigger
```

Open a throwaway **Draft PR** targeting `develop`.

- [ ] **Step 2: Verify triggered workflows, link evidence on issue #167, and clean up**

Confirm on the Draft PR Checks tab:
- `Compose and tester checks` (`Compose configuration and bind mounts` + `Tester launcher scripts`) triggered and passed.
- `Container images` and `SBOM and legal notices` did **not** trigger.

Link that Actions run URL in a comment on issue #167, close the Draft PR without merging, delete the remote branch `verify/167-overlay-only-trigger`, and return to `167-run-graph-integration-and-compose-deployment-checks-in-ci` (or `develop`).
