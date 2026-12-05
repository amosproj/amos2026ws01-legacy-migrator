# Pinned Catalog `step-06` handoff fixture

Self-contained canonical handoff fixture for the `legacy-example-catalog-service` component at migration stage `step-06`, used by [`tests/integration/test_catalog_handoff_chat.py`](../../integration/test_catalog_handoff_chat.py).

## Provenance

- **Repository (`repoId`)**: `legacy-example-catalog-service`
- **Stage**: `step-06`
- **Input commit SHA**: `474422cf156eb9bcce4267578b089a15edcc3733`
- **Snapshot ID**: `78984897aa3f7ccac2228072e4b784c503061570f6c68c23c6ebde827cce8b38`
- **Extractor**: `graphify` `0.9.100`, `declarationRanges`: `tree-sitter-v1`, `graphMode`: `per-component`
- **Counts**: 10 source files (`sources.jsonl`), 72 entity facts (`entities.jsonl`), 136 relationship facts (`relationships.jsonl`), 0 handoff issues

## How it was obtained

1. The 10 source rows in `sources.jsonl` come unchanged from [`../catalog-service-step-06-sources.jsonl`](../catalog-service-step-06-sources.jsonl) (originally captured from the pinned `step-06` reference checkout in PR #125).
2. Each source file was materialized verbatim (preserving CRLF line endings) into a temporary directory, then processed from `backend/` using the locked pipeline adapters:
   - `GraphifyAdapter().build(...)` on `ComponentCheckout(repo_id="legacy-example-catalog-service", origin="legacy", ref="step-06", commit_sha="474422cf156eb9bcce4267578b089a15edcc3733", ...)`
   - `write_relationship_handoff([graph_path], sources_jsonl, output_dir, graph_mode="per-component")`
3. Auxiliary `code-graphs.jsonl` was omitted so the fixture directory holds only the four handoff files read by `persist_handoff`, `read_relationship_handoff`, and `GRAPH_RUN_DIR`:
   - `snapshot-identity.json`
   - `entities.jsonl`
   - `relationships.jsonl`
   - `sources.jsonl`

## Key route observations

- `CategoryResource` (`class`): `src/main/java/com/ibm/catalog/CategoryResource.java` `L17-L49`
- `ProductResource` (`class`): `src/main/java/com/ibm/catalog/ProductResource.java` `L28-L100`

Existing [`../catalog-service-step-06-entities.jsonl`](../catalog-service-step-06-entities.jsonl) and [`../catalog-service-step-06-sources.jsonl`](../catalog-service-step-06-sources.jsonl) remain untouched for #156 (`test_graph_fragments.py`) and #31 (`test_acceptance_baseline.py`).
