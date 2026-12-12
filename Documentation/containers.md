# Build and publish the SunsetTracker images

To run the mid-project demo using published images, follow the
[tester setup](../SETUP.md).

## Build from source

From the repository root, run `docker compose up --build` for a development smoke
test with the mock LLM provider. Open <http://localhost:3000> and check
<http://localhost:8000/api/health>. Stop this stack with `docker compose down`.

To build an image pair for the tester launcher, use the integrated checkout
containing the graph pipeline and tester setup.

```bash
docker build --platform linux/amd64 -t sunsettracker-backend:local backend
docker build --platform linux/amd64 -t sunsettracker-frontend:local frontend
```

Select those two images with `SUNSETTRACKER_BACKEND_IMAGE` and
`SUNSETTRACKER_FRONTEND_IMAGE` as described in the [tester setup](../SETUP.md).

### Saved runs for the stage comparison

Both Compose files (`docker-compose.yml` and `docker-compose.tester.yml`) mount
saved ingestion runs read-only into the backend at `/app/compare` and set
`COMPARISON_RUNS_DIR=/app/compare`. The host folder defaults to
`./backend/comparison-runs`. That folder is tracked in Git and contains only a
README ([`backend/comparison-runs/README.md`](../backend/comparison-runs/README.md)),
so it exists in every checkout. Choose another one with
`COMPARISON_RUNS_HOST_DIR`, for example in `.env`. To use the local runs of
the ingestion pipeline, set
`COMPARISON_RUNS_HOST_DIR=./backend/code-ingestion-pipeline/.cache/compare`.
The expected layout is `<dir>/<stage>/<run>/`, such as
`step-05/20261128T122354Z-4ub8fsl1/`. The backend picks the newest run per
stage.

Without saved runs for a stage, `POST /api/comparison` answers with state
`insufficient_data`; the rest of the app works as before. If a custom host
folder does not exist, Docker creates it empty. This mount is interim: it goes
away once the comparison reads from Neo4j (#159, PR #196).

The backend container runs as UID 10001, so the saved runs must be readable by
that user. The ingestion creates each run folder with mode `700`; before
mounting runs, make them readable, for example
`chmod -R o+rX <runs dir>` with the folder from `COMPARISON_RUNS_HOST_DIR`.
Unreadable runs are answered with state `insufficient_data` and a problem such
as `step-05: cannot read saved run (permission denied)`.

## Published images

| Image | Build context |
| --- | --- |
| `ghcr.io/amosproj/amos2026ws01-legacy-migrator-backend` | [backend/](../backend/) |
| `ghcr.io/amosproj/amos2026ws01-legacy-migrator-frontend` | [frontend/](../frontend/) |

The [container workflow](../.github/workflows/container-images.yml) builds both
images on `linux/amd64`. It publishes matching `sha-…` tags and rolling branch
tags such as `develop`. A version tag such as `v1.2.3` publishes image tag
`1.2.3`. Use a matching pair from the same build to reproduce a demo.

## Frontend and backend addresses

By default the React app sends `/api` requests to its own origin. The frontend
container proxies these requests to the backend, so the tester can choose free
ports at launch without rebuilding the image. For a separately hosted API,
pass `--build-arg VITE_BACKEND_URL=https://your-api-host` to `docker build`
for the frontend and configure `CORS_ORIGINS` on the backend to allow the
frontend origin.
