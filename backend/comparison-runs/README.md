# Saved runs for the stage comparison

Docker Compose mounts this folder read-only into the backend container at
`/app/compare` (`COMPARISON_RUNS_DIR`), which `POST /api/comparison` reads.
It is empty in a fresh checkout, so the mount source always exists. Without
runs, the API answers with state `insufficient_data`.

## Layout

```text
comparison-runs/
  <stage>/        for example step-05
    <run>/        for example 20261128T122354Z-4ub8fsl1, with the ingestion output including sources.jsonl
```

The backend uses the newest run per stage, meaning the last folder name in
sort order.

## Filling it

Either copy saved ingestion runs into this folder using the layout above (Git
ignores everything here except this README and `.gitignore`), or point Compose
at another folder with the same layout, for example the local runs of the
ingestion pipeline. Set this in the root `.env` or in the shell:

```bash
COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare
```

This folder is a temporary solution. It is removed once the comparison
reads from Neo4j (#159, PR #196).
