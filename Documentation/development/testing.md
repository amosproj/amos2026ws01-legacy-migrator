# SunsetTracker testing guide

Single reference for running automated tests, static checks, and Neo4j integration verification across the repository.

> **Launcher verification**: Tests and checks for application startup and the root launchers (see [`SETUP.md`](../../SETUP.md) for the root launchers and local development commands) are owned by #160. `scripts/manual_acceptance_test.sh` is the manual acceptance smoke script for #31.

## Test suites and checks

| Suite | Location | Working directory | Command | Prerequisites |
|---|---|---|---|---|
| Unified backend suite (API + ingestion) | `backend/tests/`, `backend/code-ingestion-pipeline/tests/` | `backend/` | `uv run --locked pytest -ra` | `uv sync --locked` in `backend/` |
| Backend query API tests only | `backend/tests/` | `backend/` | `uv run --locked pytest tests -v` | `uv sync --locked` in `backend/` |
| Code ingestion pipeline tests only | `backend/code-ingestion-pipeline/tests/` | `backend/code-ingestion-pipeline/` | `uv run --locked --project .. pytest tests -v` | `uv sync --locked` in `backend/` |
| Database access extraction unit tests | `backend/code-ingestion-pipeline/tests/test_database_access.py` | `backend/` | `uv run --locked pytest code-ingestion-pipeline/tests/test_database_access.py -q` | `uv sync --locked` in `backend/` |
| Backend lint, format, and typecheck | `backend/` | `backend/` | `uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked ty check` | `uv sync --locked` in `backend/` |
| Recorded-export Catalog Neo4j check | `backend/tests/integration/test_catalog_handoff_chat.py` | `backend/` | `uv run --locked python scripts/verify_catalog_neo4j.py` | Docker + locked backend env (no private checkout, GitHub credentials, or Ollama) |
| Ingestion Neo4j persistence tests | `backend/code-ingestion-pipeline/tests/test_neo4j_persistence.py` | `backend/` | `NEO4J_TEST_URI=bolt://127.0.0.1:17687 uv run --locked pytest code-ingestion-pipeline/tests/test_neo4j_persistence.py -q` | Disposable Neo4j (`NEO4J_AUTH=neo4j/test-only-password`) |
| Frontend Vitest & build checks (owned by #157) | `frontend/src/**/*.test.{ts,tsx}` | `frontend/` | `npm ci && npm run lint && npm run typecheck && npm test && npm run build` | Node.js 20 or 22 + npm |
| SBOM license expression tests | `scripts/sbom/test_check_licenses.py` | repository root | `python3 -m unittest discover -s scripts/sbom -p 'test_*.py'` | Python 3.12+ |
| Work-package tooling tests | `scripts/test_work_package.py` | repository root | `python3 -m unittest discover -s scripts -p 'test_*.py'` | Python 3.12+ (`git` CLI) |

### Backend discovery and CI checks

From `backend/`, `pyproject.toml` configures `testpaths = ["tests", "code-ingestion-pipeline/tests"]`, so `uv run --locked pytest -ra` collects and runs both suites once with zero duplicate node IDs. The CI workflow (`.github/workflows/backend-tests.yml`) also verifies bytecode compilation and API startup from `backend/`:

```bash
uv run --locked python -m compileall -q app shared_contracts code-ingestion-pipeline/src
uv run --locked python -c "
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    r = client.get('/api/health')
    assert r.status_code == 200, r.text
"
```

## Recorded-export Neo4j integration vs. fresh ingestion

SunsetTracker separates hermetic recorded-export checks from opt-in checks that require a local checkout of the private reference repository.

### 1. Recorded-export Catalog Neo4j integration (no private checkout required)

Run from `backend/`:

```bash
uv run --locked python scripts/verify_catalog_neo4j.py
```

This zero-flag runner:

1. Starts a disposable `neo4j:2026.10.2` container on an ephemeral `127.0.0.1` port with `--tmpfs /data` and `NEO4J_AUTH=neo4j/change-this`.
2. Polls `database="neo4j"` with `RETURN 1` until Neo4j is ready to serve queries (failing fast with container logs if the container exits early).
3. Strips host overrides (`REFERENCE_SOURCE`, `NEO4J_URI`, `LLM_*`, `GRAPH_RUN_DIR`, `SOURCE_LOAD_RESULT`, `PYTEST_ADDOPTS`) and runs `tests/integration/test_catalog_handoff_chat.py` against the committed [`backend/tests/fixtures/catalog-step-06-handoff/`](../../backend/tests/fixtures/catalog-step-06-handoff/README.md) fixture:
   - Imports the fixture through `persist_handoff`, verifies persisted ownership paths and context association (`test_catalog_handoff_persists_ownership_paths_and_supports_context_association`), and checks Catalog neighbor traversal from chat citations (`test_chat_citation_opens_persisted_catalog_neighbors`).
   - Exercises `POST /api/chat` with `MockLlmProvider`, verifying pinned citations at `ProductResource.java:28` (`L28-L100`) and `CategoryResource.java:17` (`L17-L49`) and matching excerpts passed to the model provider.
   - Exercises a temporary modified `sources.jsonl` copy and verifies `commit_sha_mismatch` is streamed before the model is called.
   - Verifies Catalog PostgreSQL updates and synthetic monolith Db2 product access in Neo4j (`test_verifies_monolith_db2_product_access_and_catalog_postgresql_updates_in_neo4j`).
4. Parses the JUnit XML report and exits non-zero if Docker or Neo4j is unavailable, 0 tests ran, any required Neo4j test was skipped or deselected, or any assertion failed.
5. Removes only the disposable Neo4j container it created and its anonymous volumes (`docker rm -f -v`), including on failure or `SIGTERM`, and exits non-zero if container removal fails.

### 2. Fresh ingestion against a local reference checkout (opt-in)

These checks inspect a real local checkout of `legacy-example-stages` (with its component submodules initialized) and are skipped when `REFERENCE_SOURCE` is unset:

- **Fresh `step-06` symbol query** (`backend/tests/test_symbol_query.py`):
  ```bash
  # Bash (from backend/)
  REFERENCE_SOURCE=/path/to/legacy-example-stages uv run --locked pytest tests/test_symbol_query.py -q
  ```
- **Fresh `step-06` Neo4j symbol query & persisted chat comparison** (`backend/tests/test_symbol_query.py`, `backend/tests/test_graph_fragments.py`):
  ```bash
  # Bash (from backend/)
  REFERENCE_SOURCE=/path/to/legacy-example-stages \
    NEO4J_QUERY_TEST_URI=bolt://127.0.0.1:17687 \
    uv run --locked pytest tests/test_symbol_query.py tests/test_graph_fragments.py -ra
  ```
- **Real `step-00` checkout loader** (`backend/code-ingestion-pipeline/tests/test_real_reference_source.py`):
  ```bash
  REFERENCE_SOURCE=/path/to/legacy-example-stages \
    uv run --locked pytest code-ingestion-pipeline/tests/test_real_reference_source.py -q
  ```
- **Real `step-05` vs `step-06` stage comparison** (`backend/tests/test_stage_compare.py`):
  Run ingestion into the comparison cache from `backend/code-ingestion-pipeline/`, then re-run pytest:
  ```bash
  uv run --locked --project .. ingest --stage step-05 --output-dir .cache/compare/step-05
  uv run --locked --project .. ingest --stage step-06 --output-dir .cache/compare/step-06
  ```

In Windows PowerShell, set environment variables with `$env:REFERENCE_SOURCE = 'D:\path\to\legacy-example-stages'` and `$env:NEO4J_QUERY_TEST_URI = 'bolt://127.0.0.1:17687'` before running `uv run --locked ...`.

## Disposable Neo4j for `test_neo4j_persistence.py`

`backend/code-ingestion-pipeline/tests/test_neo4j_persistence.py` uses `NEO4J_AUTH=neo4j/test-only-password` and `NEO4J_TEST_URI`:

```bash
docker run --rm -d --name amos-neo4j-persistence-test \
  -p 127.0.0.1:17687:7687 --tmpfs /data \
  -e NEO4J_AUTH=neo4j/test-only-password neo4j:2026.10.2
```

Then from `backend/`:

```bash
NEO4J_TEST_URI=bolt://127.0.0.1:17687 \
  uv run --locked pytest code-ingestion-pipeline/tests/test_neo4j_persistence.py -q
docker stop amos-neo4j-persistence-test
```

## Optional skip reasons in `uv run --locked pytest -ra`

| Skip reason / variable | Affected tests | How to enable |
|---|---|---|
| `NEO4J_QUERY_TEST_URI` | `tests/integration/test_catalog_handoff_chat.py` (5 Neo4j tests) | Run `uv run --locked python scripts/verify_catalog_neo4j.py` from `backend/` or point `NEO4J_QUERY_TEST_URI` at a disposable Neo4j (`neo4j/change-this`). |
| `NEO4J_TEST_URI` | `code-ingestion-pipeline/tests/test_neo4j_persistence.py` (21 tests) | Start a disposable Neo4j (`neo4j/test-only-password`) and set `NEO4J_TEST_URI`. |
| `REFERENCE_SOURCE` | `tests/test_symbol_query.py` (9 fresh-export tests), `code-ingestion-pipeline/tests/test_real_reference_source.py` (1 test) | Set `REFERENCE_SOURCE` to your local `legacy-example-stages` checkout with submodules initialized. |
| `NEO4J_QUERY_TEST_URI` + `REFERENCE_SOURCE` | `tests/test_graph_fragments.py::test_chat_uses_the_persisted_catalog_fragments`, `tests/test_symbol_query.py::test_catalog_query_matches_neo4j` | Set both `REFERENCE_SOURCE` and `NEO4J_QUERY_TEST_URI` against a disposable Neo4j (`neo4j/change-this`). |
| `.cache/compare/step-05` & `step-06` | `tests/test_stage_compare.py::test_real_step_05_to_step_06` | Run `ingest` for `step-05` and `step-06` into `backend/code-ingestion-pipeline/.cache/compare/`. |

## SBOM policy check

After `scripts/sbom/regenerate_sbom.sh` or SBOM edits, verify dependency licenses from the repository root:

```bash
python3 -m unittest discover -s scripts/sbom -p 'test_*.py'
python3 scripts/sbom/check_licenses.py sbom.spdx.json
```
