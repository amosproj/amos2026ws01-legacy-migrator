# Build and publish the SunsetTracker images

To run the mid-project demo using published images, follow the
[tester setup](../SETUP.md).

## Build from source

From the repository root, run `docker compose up --build` for a development smoke
test with the mock LLM provider. Open <http://localhost:3000> and check
<http://localhost:8000/api/health>. Stop this stack with `docker compose down`.

### Ingestion from the UI

The development stack starts without preloading a stage. To ingest one from the
Query Terminal, the backend needs an `ssh-agent` with a GitHub key that can read
the reference stages, as described in the [tester setup](../SETUP.md). Load the
key with `ssh-add` and set these variables in `.env` before
`docker compose up --build`.

| Docker | `SUNSETTRACKER_SSH_AUTH_SOCK` | `SUNSETTRACKER_UID` / `SUNSETTRACKER_GID` |
| --- | --- | --- |
| Docker Desktop (macOS, Windows, Linux) | `/run/host-services/ssh-auth.sock` | not needed |
| Docker Engine on Linux | value of `echo $SSH_AUTH_SOCK` | output of `id -u` / `id -g` |

Without an agent the stack still starts, and the stage selector reports
“No SSH agent is forwarded to the backend”. The checkout and ingestion runs are
kept in the `reference-checkout` and `graph-run` volumes; `docker compose down
--volumes` removes them together with the Neo4j data. After a successful run the
chat uses the published source export, as in the tester stack.

To build an image pair for the tester launcher, use the integrated checkout
containing the graph pipeline and tester setup.

```bash
docker build --platform linux/amd64 -t sunsettracker-backend:local backend
docker build --platform linux/amd64 -t sunsettracker-frontend:local frontend
```

Select those two images with `SUNSETTRACKER_BACKEND_IMAGE` and
`SUNSETTRACKER_FRONTEND_IMAGE` as described in the [tester setup](../SETUP.md).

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
