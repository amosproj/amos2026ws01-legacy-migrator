# Backend

Python backend of SunsetTracker. It has two parts:

1. **Query API** (FastAPI, tickets #24/#25): the application server the
   frontend talks to. It streams LLM-backed answers through a provider-agnostic
   seam: without configuration a mock provider answers; with configuration any
   OpenAI-compatible endpoint is used (a local Ollama server or a future
   external API provider).
2. **Ingestion pipeline**, including the reference loader (ticket #17): checks
   out a reference stage, loads its files, and generates component graphs and
   canonical facts. Setup, configuration, usage and tests are described in the
   [pipeline setup guide](code-ingestion-pipeline/README.md).

Run all commands from this folder.

## API (query server)

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/chat` | POST | Submit `query` and optional `step_id`. The NDJSON stream carries model labels, source evidence when configured, and streamed answer text or an error. |
| `/api/comparison` | POST | Compare two analyzed stages, sent as `{"earlierStage": "step-05", "laterStage": "step-06"}`, with the #131 stage comparison. Returns `state: "ready"` with component, file, symbol and relationship changes and their commit-pinned evidence, or `state: "insufficient_data"` with `problems`. `503` when `COMPARISON_RUNS_DIR` is not configured; `422` for invalid or equal stages. |
| `/api/health` | GET | Liveness check (`{"status": "ok", ..., "model": "..."}`) |
| `/api/repositories` | GET | Mock repository list for the frontend picker (real loading is ticket #17) |
| `/api/source-fragment` | POST | Resolve a stage and `SourceSpan` to full source lines and a commit-pinned GitHub link |

The chat answer is streamed as newline-delimited JSON so the frontend can
render tokens as they arrive and cancel long-running generations. Invalid
requests are rejected with HTTP 422; LLM failures arrive as an `error` event
inside the stream.

## Setup and start

See the [development setup](../SETUP.md#development-setup) for prerequisites and
the commands to start the API and frontend from source.
For the demo with prebuilt images, follow the [tester setup](../SETUP.md).

## Tests and CI checks

Run the unified backend test suite (covering both `tests/` and `code-ingestion-pipeline/tests/`) and static checks from `backend/`:

```bash
cd backend
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -ra
```

Verify Catalog citations end-to-end against a disposable Neo4j container (Docker only; no private reference checkout, GitHub credentials, or Ollama required):

```bash
uv run --locked python scripts/verify_catalog_neo4j.py
```

See the [testing guide](../Documentation/development/testing.md) for all suite commands, CI startup checks, skip prerequisites, and opt-in fresh-ingestion tests against `REFERENCE_SOURCE`.

Backend callers pass a reader for the selected snapshot to `app.symbol_query.query_snapshot_symbols` using the migration step, the `snapshotId` from `snapshot-identity.json`, and the repository ID (for example `legacy-example-catalog-service`), supplying entities via `load_snapshot(snapshot_id).all_entities.values()`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `CORS_ORIGINS` | `localhost` and `127.0.0.1` on HTTP ports `3000` and `5173` | Comma-separated origins allowed to call the API directly |
| `LLM_BASE_URL` | *(unset → mock)* | Base URL of an OpenAI-compatible endpoint, e.g. `http://127.0.0.1:11434/v1` for a local Ollama server |
| `LLM_NAME` | *(unset → mock)* | Model name to request, e.g. `qwen3.5:2b` |
| `LLM_API_KEY` | *(empty)* | API key for external providers; may stay empty for local servers |
| `LLM_TIMEOUT_SECONDS` | `600` | Request timeout for LLM calls (local CPU inference can be slow) |
| `LLM_EXTRA_BODY` | *(empty)* | JSON object merged into every completion request for server/model-specific fields, e.g. `{"think": false}` to disable reasoning on thinking models |
| `NEO4J_BROWSER_URL` | *(unset → no link)* | Neo4j Browser URL for the **Open in Neo4j Browser** link in the relationship sidebar, optionally with a `dbms` parameter. Must be reachable from the user's web browser. Compose sets it for the development stack, see [Neo4j Browser](../Documentation/neo4j-browser.md). |
| `SOURCE_LOAD_RESULT` | *(unset)* | Path to the `sources.jsonl` from an ingestion run, loaded at API startup |
| `GRAPH_RUN_DIR` | *(unset)* | Directory of per-stage pointers to completed ingestion runs, or a single existing run with `snapshot-identity.json` and `sources.jsonl`. Takes precedence over `SOURCE_LOAD_RESULT`. UI ingestion publishes here after Neo4j persistence, without modifying previous run files. |
| `COMPARISON_RUNS_DIR` | *(unset → 503)* | Folder of saved ingestion runs for `POST /api/comparison`, laid out as `<dir>/<stage>/<run>/`. Compose sets it to `/app/compare`. |
| `COMPARISON_RUNS_HOST_DIR` | `./backend/comparison-runs` | Compose only: host folder mounted read-only at `/app/compare` in the backend container. The default folder is tracked and empty apart from its README. |

`POST /api/comparison` uses the newest run (last folder name in sort order)
under `<dir>/<stage>/`, for example
`step-05/20261128T122354Z-4ub8fsl1/`. To use the local runs of the ingestion
pipeline in Compose, set
`COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare`
(in `.env` or the shell); see [`comparison-runs/README.md`](comparison-runs/README.md).
Each run needs the
ingestion output, including `sources.jsonl`. If a stage has no saved run, or
the run is incomplete, the API answers `200` with state `insufficient_data` and
names the stage in `problems`. If `COMPARISON_RUNS_DIR` is unset or not an
existing folder, it answers `503`. This folder source is interim: once the
comparison reads from Neo4j (#159, PR #196), the variables are no longer needed.

The saved runs must be readable by `SUNSETTRACKER_UID` (default `10001`). The
ingestion creates each run folder with mode `700`, so open the
runs up before using them in Compose, for example
`chmod -R o+rX backend/code-ingestion-pipeline/.cache/compare` (or your
`COMPARISON_RUNS_HOST_DIR`). Otherwise the API answers `insufficient_data` with
a problem such as `step-05: cannot read saved run (permission denied)`.

For the API started from source, set model variables in the current terminal.
Use the root `.env` file for the development Compose stack. To test against
Ollama, start it first and install the model with `ollama pull qwen3.5:2b`.
From `backend/`:

```bash
LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_NAME=qwen3.5:2b \
  uv run --locked uvicorn app.main:app --reload
```

```powershell
$env:LLM_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:LLM_NAME = 'qwen3.5:2b'
uv run --locked uvicorn app.main:app --reload
```

## Structure

```
backend/
├── app/                      # query API (FastAPI)
│   ├── main.py               # app, routes, CORS, provider lifecycle
│   ├── schemas.py            # Pydantic request/response models
│   ├── query_service.py      # QueryService seam (mock + LLM-backed)
│   ├── llm.py                # LlmProvider seam (mock + OpenAI-compatible)
│   └── repositories.py       # mock repository list
├── code-ingestion-pipeline/  # loader, Graphify adapters, configuration and tests
├── shared_contracts/         # canonical ingestion and graph/query contracts
├── tests/                    # query API and graph contract tests
├── pyproject.toml
├── run.sh                    # one-command start (Linux)
└── run.ps1                   # one-command start (Windows Terminal)
```

The `LlmProvider` protocol in `app/llm.py` is the seam for ticket #25: adding a
new provider (e.g. an external API) only requires a new implementation plus
configuration — consuming components never change. `QueryService` receives the
resolved excerpts from the chat route and passes them to the model.

## Ingestion pipeline

The `code-ingestion-pipeline/` directory contains the loader and Graphify
integration. It shares `backend/.venv`, `pyproject.toml`, and `uv.lock` with the API.
After `uv sync --locked`, run it from that directory with `uv run --project .. ingest`
(plus `persist-handoff` and `associate-context`). `PipelineService.run` and
`ingest_step` keep their existing call signatures, emit `graph-context.json`,
and pass `context=GraphContext` to `PersistenceWriter.persist_handoff`.
Follow the [complete setup guide](code-ingestion-pipeline/README.md) for configuration,
API/port updates, and canonical output details.

In the containerized tester and the development Compose stack, the API also
exposes `GET /api/ingestion/stages`, `POST /api/ingestion`, and
`GET /api/ingestion` for the Query Terminal's stage selector and background-job
polling. Compose configures the reference source, writable checkout/output
volumes, and SSH-agent socket; see the root
[tester setup guide](../SETUP.md#full-tester-run) and the
[container guide](../Documentation/containers.md#ingestion-from-the-ui). The
tester's `step-06` startup preload remains separate from UI-triggered runs.

### Try a source fragment from step-06

With the reference source configured as described in the pipeline guide, run
these commands from `backend/` in a Bash terminal.

```bash
cd code-ingestion-pipeline
uv run --project .. ingest --stage step-06 --components catalog-service \
  --out .cache/catalog-step-06.jsonl
cd ..
SOURCE_LOAD_RESULT=code-ingestion-pipeline/.cache/catalog-step-06.jsonl \
  uv run uvicorn app.main:app
```

In a second terminal, send the position of `ProductCategory` in that stage.
`catalog-service` is the ingestion selector and `legacy-example-catalog-service`
is the `repoId` in the export.

```bash
curl -fsS http://127.0.0.1:8000/api/source-fragment \
  -H 'Content-Type: application/json' \
  -d '{
    "stage": "step-06",
    "repoId": "legacy-example-catalog-service",
    "path": "src/main/java/com/ibm/catalog/ProductCategory.java",
    "commitSha": "474422cf156eb9bcce4267578b089a15edcc3733",
    "startLine": 7,
    "endLine": 7
  }'
```

The response contains `@Entity` and a link ending in `ProductCategory.java#L7-L7`.
The lookup returns inclusive Git line ranges for LF and CRLF files. Each
repository has one pinned revision per stage in the source export.
Changing the commit to another valid SHA returns HTTP 404 with the
`commit_sha_mismatch` error code.

## Catalog chat demo with Neo4j

Use the [root tester launcher](../SETUP.md#3-start-from-the-sunsettracker-repo-root)
to import the graph and ask the Catalog demo question. Both excerpts go into the
model request and appear below the answer with links to the imported commit.

This lookup covers named Catalog symbols and route questions for the configured
run. A missing stage, missing hit or mismatched revision produces a visible
chat error. With no graph run configured, the chat uses the model alone.

To automate the example against a disposable Neo4j, run from `backend/`:

```bash
REFERENCE_SOURCE=/path/to/legacy-example-stages NEO4J_QUERY_TEST_URI=bolt://127.0.0.1:17687 \
  uv run --locked pytest tests/test_graph_fragments.py -k persisted_catalog -q
```

