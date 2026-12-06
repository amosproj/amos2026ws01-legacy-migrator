# #160 3 - Refactor: Align developer startup configuration

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/160 · Branch: `160-3-refactor-align-developer-startup-configuration` · Base: `develop@be7369f`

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
2. I want / need `backend/run.sh`, `backend/run.ps1`, and the development Compose configuration to share one documented configuration contract and honour the same model settings for both default local Ollama and explicitly configured endpoints,
3. So that starting the application from source or development Compose behaves predictably across Linux, macOS, and Windows without hard-coded URLs, silently dropped environment variables, or misleading `.env` files.

#### Acceptance criteria
* A shared flat defaults file `backend/launcher-defaults.conf` defines the common developer launcher defaults (`OLLAMA_PORT=11434`, `LLM_NAME=qwen3.5:2b`, `HOST=127.0.0.1`, `PORT=8000`) as plain `KEY=VALUE` lines (avoiding `.env*`, which `backend/.gitignore` ignores). Both `backend/run.sh` and `backend/run.ps1` read these defaults, with caller shell environment variables always taking precedence.
* `backend/run.sh` and `backend/run.ps1` honour the same documented model settings (`LLM_BASE_URL`, `LLM_NAME`, `LLM_API_KEY`, `LLM_EXTRA_BODY`, `LLM_TIMEOUT_SECONDS`) and local-vs-explicit endpoint rules:
  * `backend/run.ps1` passes the resolved `$llmBaseUrl` to the backend instead of hard-coding `http://127.0.0.1:$ollamaPort/v1`.
  * Local Ollama management (probing `http://127.0.0.1:${OLLAMA_PORT}/api/version`, reusing an already-running instance or starting `ollama serve` with `OLLAMA_HOST=127.0.0.1:${OLLAMA_PORT}`, failing with a non-zero exit code if startup times out, and verifying `LLM_NAME` is pulled against that `OLLAMA_HOST`) runs only when `LLM_BASE_URL` is unset or matches the local Ollama URL (`http://127.0.0.1:${OLLAMA_PORT}/v1` or `http://localhost:${OLLAMA_PORT}/v1`, ignoring any trailing slash).
  * When `LLM_BASE_URL` points to any other explicit endpoint (a remote provider or a custom local host/port), both launchers skip requiring or starting Ollama and skip the local model check, passing `LLM_BASE_URL` verbatim to the backend.
  * `LLM_EXTRA_BODY` stays unset by default in both launchers (forwarded verbatim only when set by the caller) so external OpenAI-compatible providers do not receive Ollama-specific fields and local reasoning output remains available unless disabled.
* Environment forwarding, prerequisite checks, and cleanup behave consistently across both source launchers:
  * `backend/run.ps1` explicitly forwards `LLM_BASE_URL`, `LLM_NAME`, and—when set in the caller session—`LLM_API_KEY`, `LLM_EXTRA_BODY`, `LLM_TIMEOUT_SECONDS`, `GRAPH_RUN_DIR`, `SOURCE_LOAD_RESULT`, `NEO4J_URI`, and `CORS_ORIGINS` into the Windows Terminal `Backend` tab using safe PowerShell escaping/encoding so JSON values in `LLM_EXTRA_BODY`, paths with spaces, or special characters do not break quoting, and `LLM_API_KEY` is never printed to console output.
  * `backend/run.ps1` checks prerequisites up front (`uv`, `wt`, `pwsh`, and `ollama` only when managing local Ollama) with actionable error messages and non-zero exit codes, omits the `Ollama` tab when Ollama is already running or not needed, omits the `Frontend` tab with a note when `npm` is missing (matching `run.sh`), and avoids failing on `ollama list` before a newly started `Ollama` tab is ready.
  * Both launchers run `uv sync --locked` instead of `uv sync`, and `backend/run.sh` tracks and terminates its background frontend fallback process on exit (for macOS and Linux environments without a supported terminal emulator).
* Development Compose and documentation align with the runtime contract:
  * `docker-compose.yml` passes `LLM_API_KEY` and `LLM_TIMEOUT_SECONDS` to the `backend` service alongside `LLM_BASE_URL`, `LLM_NAME`, and `LLM_EXTRA_BODY`, while keeping `LLM_BASE_URL` and `LLM_NAME` empty by default so `docker compose up` continues starting with the mock provider out of the box.
  * Root `.env.example` documents all five `LLM_*` variables (adding commented `LLM_TIMEOUT_SECONDS=600`) and clarifies that `.env` configures `docker compose`, while the unused `backend/.env.example` is removed.
  * `backend/README.md` documents `backend/launcher-defaults.conf`, `OLLAMA_PORT`, `HOST`, `PORT`, the actual `CORS_ORIGINS` default from `backend/app/main.py` (`http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173`), and copyable Bash and PowerShell invocations for both default local Ollama and an explicitly configured endpoint (noting that source launchers read shell environment variables, not `.env`).
* Automated tests in `backend/tests/test_launchers.py` verify `backend/launcher-defaults.conf`, `backend/run.sh`, `backend/run.ps1` (via `pwsh` when installed, including CI `ubuntu-latest`), and `docker-compose.yml` / `.env.example` parity using stub binaries (`uv`, `ollama`, `curl`, `wt`) in a temporary `PATH` without requiring a running Ollama server, Docker daemon, or new dependencies.
* All backend CI checks (`ruff check`, `ruff format --check`, `ty check`, query API tests, ingestion pipeline tests, bytecode compilation, and `/api/health` startup check) pass, and manual verification on both `backend/run.sh` and `backend/run.ps1` confirms the backend receives both the default Ollama configuration and an explicitly configured endpoint.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153 with one completed `## Refactoring work package` comment covering scope, behaviour to preserve, dependencies, and repeatable validation.
* Reviewed PR merged into `develop` recording the validation commands, inputs, and observed results (including default Ollama and explicit-endpoint checks on both `backend/run.sh` and `backend/run.ps1`, plus `docker compose config`), with any `.work/` tracking file removed before merge.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem

Developer startup configuration is duplicated and inconsistent across `backend/run.sh`, `backend/run.ps1`, `docker-compose.yml`, `.env.example`, `backend/.env.example`, and `backend/README.md`:

* `backend/run.ps1` computes `$llmBaseUrl` from `$env:LLM_BASE_URL` on line 15 for the local-model check, then ignores it on line 26 and passes a hard-coded ``$env:LLM_BASE_URL='http://127.0.0.1:$ollamaPort/v1'`` to the backend tab. Because `wt` hands off to an existing Windows Terminal host process, caller session variables (`LLM_API_KEY`, `LLM_EXTRA_BODY`, `LLM_TIMEOUT_SECONDS`, `GRAPH_RUN_DIR`, `SOURCE_LOAD_RESULT`, `NEO4J_URI`, `CORS_ORIGINS`) are also not reliably forwarded into the backend tab.
* Both launchers still touch local Ollama when `LLM_BASE_URL` points to an external endpoint: `backend/run.sh` unconditionally starts (or fails looking for) `ollama serve` on lines 23–34 before checking `$LLM_BASE_URL` on line 37, and `backend/run.ps1` unconditionally opens an `Ollama` tab without checking if Ollama is already running or setting `OLLAMA_HOST` for `OLLAMA_PORT`. `run.ps1` also calls `ollama list` before starting Ollama (which fails if Ollama is not already running as a service).
* Smaller parity and reliability gaps remain in both scripts: `run.sh` does not pass `OLLAMA_HOST` to `ollama list`, does not fail if `ollama serve` times out after 30s, and does not terminate its background frontend fallback process on exit (affecting macOS and headless Linux); `run.ps1` lacks upfront prerequisite checks and safe escaping for JSON/path values; both scripts run `uv sync` rather than `uv sync --locked`.
* Nearby development config also drifts: `docker-compose.yml` omits `LLM_API_KEY` and `LLM_TIMEOUT_SECONDS` even though root `.env.example` documents `LLM_API_KEY`; `backend/.env.example` advertises uncommented Gemini settings that nothing in `backend/` ever loads; and `backend/README.md` documents an outdated `CORS_ORIGINS` default (`http://localhost:5173` instead of the `3000`/`5173` list in `backend/app/main.py`).

#### Behaviour to preserve

* **Default source startup (`./run.sh` / `.\run.ps1`):** With no `LLM_*` variables set, both launchers default to local Ollama at `http://127.0.0.1:11434/v1` and model `qwen3.5:2b`, start `uvicorn app.main:app` on `127.0.0.1:8000`, and start the frontend preview (`npm run build && npm run preview` on port `3000`) when `npm` is available.
* **Existing service reuse and cleanup:** An already-running Ollama instance on `127.0.0.1:${OLLAMA_PORT}` is reused and left running when the launcher exits; only processes spawned by this invocation are cleaned up.
* **Existing README workflows:** Passing `GRAPH_RUN_DIR` (as in `backend/README.md` and `backend/code-ingestion-pipeline/demo-data/step-06-full/README.md`) or explicit `LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_NAME=qwen3.5:2b LLM_EXTRA_BODY='{"think": false}'` continues to work on both Bash and PowerShell.
* **Direct API and development Compose defaults:** Running `uv run uvicorn app.main:app` directly or `docker compose up` with no `.env` continues to start the backend with `MockLlmProvider` (no model server required).
* **Existing terminal UX:** `backend/run.sh` runs the backend in the current terminal and opens the frontend in a separate Linux terminal window when available (falling back to a cleaned-up background process otherwise); `backend/run.ps1` keeps the Windows Terminal (`wt` + `pwsh`) tabbed workflow documented in `SETUP.md`.
* **Consumers:** Developers on Linux, macOS, and Windows running `backend/run.sh`, `backend/run.ps1`, `docker compose up`, or `docker compose -f docker-compose.yml -f docker-compose.graph.yml up`, plus `backend/README.md` and `backend/code-ingestion-pipeline/demo-data/step-06-full/README.md`.

#### Scope

* **Owns:** `backend/launcher-defaults.conf` (new), `backend/run.sh`, `backend/run.ps1`, `backend/tests/test_launchers.py` (new), `docker-compose.yml`, `.env.example`, `backend/.env.example` (delete), and `backend/README.md` (configuration table, launcher usage, and structure section).
* **Design boundary:** Keep shared launcher defaults in the single flat `KEY=VALUE` file `backend/launcher-defaults.conf` (`OLLAMA_PORT`, `LLM_NAME`, `HOST`, `PORT`) read directly by native `run.sh` and `run.ps1` (no Python-to-shell IPC bridge and no `.env` file loading in the source launchers). Keep `backend/app/` untouched.
* **Out of scope:** Fresh ingestion from private Git repositories in Docker, `run-tester.sh`, `run-tester.ps1`, `docker-compose.tester*.yml`, and `SETUP.md` (owned by #148); `Documentation/` consolidation (owned by package 6); relocating launcher scripts or updating root `README.md` layout map (owned by package 7); CI workflow edits (owned by package 5); backend runtime code in `backend/app/` (no overlap with #156); frontend files (owned by #157).

#### Depends on

none (direct sub-issue of #153; can be implemented independently of #148 and the other refactoring work packages).

#### Validation

1. **Backend CI checks (from `backend/`):**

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

2. **Automated launcher and Compose parity tests (`backend/tests/test_launchers.py`, from `backend/`):**
   * Confirm `backend/launcher-defaults.conf` loads cleanly and `backend/.env.example` does not exist.
   * Confirm `run.sh` tests run with stub binaries (`uv`, `ollama`, `curl`, `npm`) in a temporary `PATH` and verify:
     * default Ollama configuration (`LLM_BASE_URL=http://127.0.0.1:11434/v1`, `LLM_NAME=qwen3.5:2b`, `OLLAMA_HOST` passed to `ollama serve` / model check, `uv sync --locked`),
     * custom `OLLAMA_PORT` propagates to `LLM_BASE_URL`, `OLLAMA_HOST`, health probe, and model check,
     * existing healthy Ollama is reused without spawning `ollama serve`, and a non-ready Ollama timeout fails with a non-zero exit code,
     * explicit remote or custom-port `LLM_BASE_URL` (with `LLM_NAME`, `LLM_API_KEY`, JSON `LLM_EXTRA_BODY`, `LLM_TIMEOUT_SECONDS`, `GRAPH_RUN_DIR`) skips `ollama` entirely (passes even when `ollama` is absent from `PATH`), forwards every setting verbatim to `uvicorn`, and never prints `LLM_API_KEY`,
     * missing `uv` or unpulled local model exits non-zero with an actionable message.
   * Confirm `run.ps1` tests execute via `pwsh` when installed (including in GitHub Actions `ubuntu-latest`, with an explicit `pytest.skip` reason only when `pwsh` is absent locally), stubbing `wt`, `uv`, `ollama`, and `npm`, and executing the captured `Backend` tab command in `pwsh` against the stub `uv` to verify:
     * default Ollama configuration and `OLLAMA_PORT` handling,
     * explicit `LLM_BASE_URL` is preserved (not overwritten with `127.0.0.1`), skips `ollama` and the `Ollama` tab, and forwards `LLM_API_KEY`, JSON `LLM_EXTRA_BODY`, `LLM_TIMEOUT_SECONDS`, `GRAPH_RUN_DIR` (including spaces), `SOURCE_LOAD_RESULT`, `NEO4J_URI`, and `CORS_ORIGINS` cleanly without quoting errors or printing `LLM_API_KEY`,
     * already-running Ollama omits the `Ollama` tab and missing `npm` omits the `Frontend` tab,
     * missing `uv` / `wt` / local `ollama` exits non-zero.
   * Confirm `docker-compose.yml` exposes `LLM_BASE_URL`, `LLM_NAME`, `LLM_API_KEY`, `LLM_EXTRA_BODY`, and `LLM_TIMEOUT_SECONDS` (all empty by default), and `.env.example` documents all five.

3. **Development Compose validation (from repository root):**

```bash
docker compose config
LLM_BASE_URL=https://example.invalid/v1 LLM_NAME=test-model LLM_API_KEY=secret-test LLM_EXTRA_BODY='{"think": false}' LLM_TIMEOUT_SECONDS=120 docker compose config
```

   * Verify the first command keeps `LLM_BASE_URL` and `LLM_NAME` empty (mock provider default) and the second renders all five `LLM_*` variables under `services.backend.environment`.

4. **Real-caller verification on both launchers (default Ollama + explicit endpoint):**
   * **Bash (`./backend/run.sh`, on Linux or macOS):**
     1. Default Ollama (with `qwen3.5:2b` pulled): run `./backend/run.sh`, check `curl -fsS http://127.0.0.1:8000/api/health` returns `"model": "openai-compatible (qwen3.5:2b)"`, submit a chat message in `http://localhost:3000` (or `POST /api/chat`), and verify `Ctrl+C` cleanly stops processes started by the script (including any background frontend fallback).
     2. Explicit endpoint (no external API key required): start a temporary local OpenAI-compatible echo listener on `127.0.0.1:18080` (e.g. a small `python3` `http.server` logging the request path, `Authorization` header presence, and JSON body), then run:

```bash
LLM_BASE_URL=http://127.0.0.1:18080/v1 \
  LLM_NAME=explicit-test-model \
  LLM_API_KEY=test-token \
  LLM_EXTRA_BODY='{"think": false}' \
  ./backend/run.sh
```

        Confirm Ollama is not started, `GET /api/health` reports `"model": "openai-compatible (explicit-test-model)"`, and a `POST /api/chat` request hits `127.0.0.1:18080/v1/chat/completions` with `Authorization: Bearer test-token`, `"model": "explicit-test-model"`, and `"think": false`.
   * **PowerShell (`.\backend\run.ps1`, on Windows with Windows Terminal and PowerShell 7):**
     1. Default Ollama: run `.\backend\run.ps1` from the repo root (or `.\run.ps1` from `backend/`), confirm Ollama is reused if already running (no duplicate `Ollama` tab) or started in an `Ollama` tab otherwise, and `GET http://127.0.0.1:8000/api/health` returns `"model": "openai-compatible (qwen3.5:2b)"`.
     2. Explicit endpoint: with the same local echo listener on `127.0.0.1:18080` (or a configured external endpoint), run:

```powershell
$env:LLM_BASE_URL = "http://127.0.0.1:18080/v1"
$env:LLM_NAME = "explicit-test-model"
$env:LLM_API_KEY = "test-token"
$env:LLM_EXTRA_BODY = '{"think": false}'
.\backend\run.ps1
```

        Confirm no `Ollama` tab is opened, `LLM_API_KEY` is not printed in launcher output, `GET http://127.0.0.1:8000/api/health` reports `"model": "openai-compatible (explicit-test-model)"`, and `POST /api/chat` reaches `127.0.0.1:18080/v1/chat/completions` with the forwarded `Authorization` header, model name, and `LLM_EXTRA_BODY` JSON.

#### Risk

Medium – touches cross-platform developer startup scripts (`run.sh`, `run.ps1`) and `docker-compose.yml`, where shell quoting and Windows Terminal environment forwarding are easy to break without automated and native-OS verification.

#### Review focus

* Check that `backend/run.ps1` never hard-codes `LLM_BASE_URL`, safely escapes/encodes all forwarded env vars into the `wt` `Backend` tab (especially JSON in `LLM_EXTRA_BODY` and paths with spaces in `GRAPH_RUN_DIR`), and never prints `LLM_API_KEY`.
* Check that neither `run.sh` nor `run.ps1` requires or starts Ollama when `LLM_BASE_URL` points to an explicit non-managed endpoint, while still managing local Ollama when `LLM_BASE_URL` is unset or explicitly targets `127.0.0.1:${OLLAMA_PORT}/v1` / `localhost:${OLLAMA_PORT}/v1`.
* Verify `run.ps1` does not fail prematurely on `ollama list` when Ollama is not yet running before `wt` starts the `Ollama` tab.
* Verify `backend/tests/test_launchers.py` actually executes both the Bash and PowerShell (`pwsh`) tests in GitHub Actions `backend-tests.yml` (not skipped in CI), and that the PR records observed results from real runs of both `run.sh` and `run.ps1`.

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
