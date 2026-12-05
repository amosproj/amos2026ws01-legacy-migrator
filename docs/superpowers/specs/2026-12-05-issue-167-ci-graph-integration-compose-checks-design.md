# Issue #167 Design: Run Graph Integration and Compose Deployment Checks in CI

**Date:** 2026-12-05
**Issue:** https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/167
**Depends on:** #163 / PR #174 (`163-4-refactor-organise-test-discovery-and-verify-cata`)
**Size:** Small change (two workflow files under `.github/workflows/`)

## Intent and Why

CI currently misses two classes of regressions that break the SunsetTracker demo and tester setup:

1. `.github/workflows/backend-tests.yml` runs two separate `pytest` commands with `-v` and never starts Neo4j, so graph-backed chat citation and `commit_sha_mismatch` regressions go undetected and skipped integration tests pass silently.
2. No CI workflow validates the root Compose overlays, repository-relative bind-mount paths, `.env.example`, or the Bash/PowerShell tester launchers (`run-tester.sh`, `run-tester.ps1`), so deployment regressions merge unchecked.

## Goals, Non-Goals, and Anti-Goals

- **Goals:**
  - Run unified backend test discovery (`uv run --locked pytest -ra`) and a parallel Neo4j Catalog integration job (`uv run --locked python scripts/verify_catalog_neo4j.py`) in `.github/workflows/backend-tests.yml`.
  - Add fast, static Compose, bind-mount, `.env.example`, and tester launcher syntax checks in a new `.github/workflows/compose-checks.yml`.
  - Keep PR feedback fast with PR-only concurrency cancellation while preserving runs on pushes to `develop` and `main`.
- **Non-goals:**
  - Changing application code, Compose overlays, tester scripts, `backend/scripts/verify_catalog_neo4j.py`, or `test_neo4j_persistence.py` (which remains opt-in).
  - Building Docker images or booting live Compose stacks in `compose-checks.yml`.
  - Adding helper scripts under `scripts/` (avoids overlap with #165).
- **Anti-goals:**
  - Any diff to `.github/workflows/container-images.yml`, `.github/workflows/sbom.yml`, `.github/workflows/frontend-tests.yml`, or `.github/workflows/work-files-guard.yml`.
  - Wrapping `verify_catalog_neo4j.py` with `continue-on-error` or duplicating Neo4j container setup in workflow YAML.
  - Allowing a Compose overlay-only PR to trigger container image builds or SBOM generation.
  - Allowing a silently skipped integration test or a vacuous 0-mount bind check to report green.

## Constraints

- Least-privilege `permissions: contents: read` on both workflows.
- `workflow_dispatch` enabled on both workflows.
- `concurrency` cancels in-progress PR runs while preserving pushes to `develop` and `main`:
  - `group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}`
  - `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`
- Runs without private reference repositories, GitHub credentials, or Ollama.
- Matches the post-#148 Compose files on `develop` (`docker-compose.yml`, `docker-compose.graph.yml`, `docker-compose.tester.yml`, `docker-compose.tester.linux.yml`, `docker-compose.tester.reference.yml`, `docker-compose.tester.remote.yml`).

## Approaches Considered

1. **Approach A (Selected): Workflow-inline YAML with a single inline `python3` validator in `compose-checks.yml`**
   - Keeps all changes strictly inside `.github/workflows/backend-tests.yml` and `.github/workflows/compose-checks.yml`.
   - Defines the 7 Compose configurations once in Python, preventing drift between coverage checking, `config -q`, and `config --format json` bind-mount checks.
   - Uses standard-library `pathlib`, `json`, and `subprocess` preinstalled on `ubuntu-latest`.
2. **Approach B (Rejected): Extract a helper script under `scripts/`**
   - Easier to unit-test directly, but violates the ticket's strict `.github/workflows/` ownership boundary and overlaps with #165.
3. **Approach C (Rejected): Pure Bash + `jq` loops in `compose-checks.yml`**
   - Duplicates the Compose matrix across coverage and config loops and makes relative/symlink path normalization more fragile than `pathlib.Path.resolve().is_relative_to()`.

## Agreed Decisions

1. **Branching & sequencing:** Stack branch `167-run-graph-integration-and-compose-deployment-checks-in-ci` onto `163-4-refactor-organise-test-discovery-and-verify-cata` (`bd6e037`) now to implement and verify both workflows immediately, then rebase onto `develop` after PR #174 merges.
2. **`.github/workflows/backend-tests.yml`:**
   - Keep `name: Backend checks`, `permissions: contents: read`, and `paths: ["backend/**", ".github/workflows/backend-tests.yml"]` (covers `backend/scripts/verify_catalog_neo4j.py`).
   - Add `workflow_dispatch` and PR-only `concurrency`.
   - Use `uv run --locked` consistently across all commands in `test` (`ruff check .`, `ruff format --check .`, `ty check`, unified `pytest -ra`, `compileall`, `/api/health`) and set `timeout-minutes: 10`.
   - Add parallel `graph-integration` job (`name: Graph integration`, `timeout-minutes: 15`, no `needs:`) running `actions/checkout@v4`, `astral-sh/setup-uv@v6` (`enable-cache: true`, `cache-dependency-glob: "backend/uv.lock"`), `uv python install 3.12`, `uv sync --locked`, and verbatim `uv run --locked python scripts/verify_catalog_neo4j.py`.
3. **`.github/workflows/compose-checks.yml`:**
   - `name: Compose and tester checks`, `permissions: contents: read`, `workflow_dispatch`, PR-only `concurrency`.
   - Trigger on `push` and `pull_request` to `[develop, main]` for `docker-compose*.yml`, `docker-compose*.yaml`, `run-tester.sh`, `run-tester.ps1`, `.env.example`, `backend/code-ingestion-pipeline/tester_ingest.py`, `backend/code-ingestion-pipeline/config/**`, and `.github/workflows/compose-checks.yml`.
   - Two parallel jobs (each `runs-on: ubuntu-latest`, `timeout-minutes: 5`):
     - `compose-config` (`Compose configuration and bind mounts`): inline `python3` step validating the 6 post-#148 Compose combinations plus `docker-compose.yml` with `--env-file .env.example`; enforces exact root coverage for `docker-compose*.{yml,yaml}`; runs `config -q` and `config --format json`; asserts every resolved repo-relative `type == "bind"` mount exists on disk and asserts at least one repo-relative mount was verified (non-vacuous check).
     - `tester-scripts` (`Tester launcher scripts`): runs `bash -n run-tester.sh`, `shellcheck -S warning run-tester.sh`, and `pwsh -NoProfile` AST parsing on `run-tester.ps1` hardened with `$ErrorActionPreference = "Stop"` and `(Resolve-Path "run-tester.ps1").Path`.
4. **CI verification & history hygiene:** Open a Draft PR targeting `develop` from the stacked branch to verify both green runs and a temporary red `graph-integration` negative commit on real GitHub Actions; drop the temporary negative commit via `git reset --hard HEAD~1` + `git push --force-with-lease` to keep history clean; rebase onto `develop` once PR #174 merges and re-verify on the clean diff. After #167 merges into `develop`, verify overlay-only triggering with a throwaway Draft PR touching only a comment in `docker-compose.tester.linux.yml`.
5. **Plan storage:** Record the implementation plan in both `.work/167-run-graph-integration-and-compose-deployment-checks-in-ci.md` and `docs/superpowers/plans/`.

## Left to the Builder

- Exact log formatting in the inline Python validator (keep output clear enough for a reviewer to see all 7 combinations and verified repo-relative bind mounts in Actions logs).
- Choosing the cleanest temporary breakage for the Task 4 negative CI commit (e.g., breaking a citation line assertion or adding an unconditional skip in `backend/tests/integration/test_catalog_handoff_chat.py`).
