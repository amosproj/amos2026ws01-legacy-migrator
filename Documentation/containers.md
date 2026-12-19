# Build and publish the SunsetTracker images

To run the mid-project demo using published images, follow the
[tester setup](../SETUP.md).

## Build from source

From the repository root, run `docker compose up --build` for a development smoke
test with the mock LLM provider. Open <http://localhost:3000> and check
<http://localhost:8000/api/health>. Stop this stack with `docker compose down`.

### Troubleshoot stalled builds

A line like `[frontend] resolving provenance for metadata file` can be the
last output from a finished frontend build while Compose waits for the backend.
An exported image and a running container are separate. Check both from the
repository root.

```bash
docker buildx history ls --local
docker buildx history logs BUILD_ID
docker compose ps -a
docker compose images
```

Replace `BUILD_ID` with the affected service's build ID. To retry with readable
logs, let the original build finish or cancel it with Ctrl+C, then build each
service separately so you can see which step is waiting. Run only the command
for the service you need to rebuild. [Docker build logs](https://docs.docker.com/reference/cli/docker/buildx/history/logs/)

```bash
docker compose --progress=plain build backend
docker compose --progress=plain build frontend
```

| Last active step | What to check |
| --- | --- |
| `RUN uv sync` | Python dependency downloads from `pypi.org` or `files.pythonhosted.org`. |
| `RUN npm ci` | npm dependency downloads. Look for an error URL in the build output. |
| `load metadata for` | Access to the base image registry shown in the log. This happens before the Dockerfile's `RUN` instructions. |
| `RUN npm run build` | Vite build output and any compilation errors. |
| Build completed, but the browser still shows the old UI | Compare the running images with the newly built ones and check `docker compose logs --tail=50 backend frontend` for startup errors. |

#### Retry dependency downloads with host networking

On Docker Engine for Linux, try this when a dependency download times out in the
build and the same URL responds from the host. During the PR #199 rebuild, the
frontend image exported successfully. The backend timed out fetching
`tree-sitter-julia` from `files.pythonhosted.org`. The host reached PyPI, while
the running backend container timed out during TLS. Rebuilding the backend with
`--network=host` completed the dependency install. The flag applies to build
steps. [Docker build networking options](https://docs.docker.com/reference/cli/docker/buildx/build/#network)

For a backend dependency timeout, build and tag the image for the development
Compose stack.

```bash
docker build --network=host --progress=plain -t sunsettracker-backend:local ./backend &&
  docker tag sunsettracker-backend:local ghcr.io/amosproj/amos2026ws01-legacy-migrator-backend:latest
```

If the frontend instead times out during `npm ci` and the npm registry is
reachable from the host, use the same workaround for that image.

```bash
docker build --network=host --progress=plain -t sunsettracker-frontend:local ./frontend &&
  docker tag sunsettracker-frontend:local ghcr.io/amosproj/amos2026ws01-legacy-migrator-frontend:latest
```

Once the local images you need are ready, recreate the app services in the
existing development stack. This command assumes Neo4j is already running and
the volumes have been initialized. It uses the local image tags and preserves
the existing volumes. [Docker Compose startup options](https://docs.docker.com/reference/cli/docker/compose/up/)

```bash
docker compose up -d --no-build --pull never --no-deps backend frontend
docker compose ps
curl -fsS http://localhost:3000/api/health
```

Then reload the browser and check the feature you rebuilt. For PR #199, the
frontend bundle contained **View Graph Node** and the backend listed the
`/api/graph/snapshots/{snapshot_id}/observations/{observation_id}/neighbors` route
in `http://localhost:8000/openapi.json`. To see the button in the UI, start a
fresh chat that returns source evidence with graph symbol data.

### Ingestion from the UI

The development stack starts without preloading a stage. By default, ingestion
from the Query Terminal uses an `ssh-agent` with a GitHub key that can read the
reference stages, as described in the [tester setup](../SETUP.md). Load the key
with `ssh-add` and set these variables in `.env` before
`docker compose up --build`.

| Docker | `SUNSETTRACKER_SSH_AUTH_SOCK` | `SUNSETTRACKER_UID` / `SUNSETTRACKER_GID` |
| --- | --- | --- |
| Docker Desktop (macOS, Linux) | `/run/host-services/ssh-auth.sock` | not needed |
| Docker Engine on Linux | value of `echo $SSH_AUTH_SOCK` | output of `id -u` / `id -g` |

On Windows, use the [PowerShell tester launcher](../SETUP.md#full-tester-run)
for SSH-based ingestion, or the local reference checkout override below for
the development stack. Docker Desktop does not forward the Windows OpenSSH
agent to the Linux containers used by SunsetTracker.

Without an agent the stack still starts, and the stage selector reports
“No SSH agent is forwarded to the backend”. The checkout and ingestion runs are
kept in the `reference-checkout` and `graph-run` volumes; `docker compose down
--volumes` removes them together with the Neo4j data. A successful ingestion
publishes a matching snapshot identity and source export for that stage.
**Comparison** still selects the chat's target stage. Ingesting a different
stage does not replace the chat's evidence.

#### Use a local reference checkout without SSH

The optional [Compose override](../docker-compose.local-reference.yml) mounts
the checkout read-only at `/reference-source` and disables SSH-agent forwarding.
The pipeline uses a separate writable Docker volume, `reference-local-workspace`,
so it does not reuse the working copy from the SSH setup.

From the repository root, point to an existing `legacy-example-stages` checkout
with the relevant stage tags and initialized component repositories containing
the pinned commits. On Linux, use the host UID/GID so Git can read the mount.

```bash
export SUNSETTRACKER_LOCAL_REFERENCE=/absolute/path/to/legacy-example-stages
export SUNSETTRACKER_UID="$(id -u)" SUNSETTRACKER_GID="$(id -g)"
docker compose -f docker-compose.yml -f docker-compose.local-reference.yml up --build
```

In the Query Terminal, select the stage and choose **Start ingestion**.
No GitHub access is needed for this path. This override is for the development
stack; the tester launchers still use SSH for their startup preload.

#### Checkout timeouts

Reading the stage list times out after 60 seconds. Checkout Git commands time
out after 120 seconds each; an SSH or submodule stall fails the job and allows a
retry. Check the backend logs for the timed-out Git operation. A failed
ingestion leaves the last published run for the stage available to chat.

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

The saved runs must be readable by `SUNSETTRACKER_UID` (default `10001`).
The ingestion creates each run folder with mode `700`; before
mounting runs, make them readable, for example
`chmod -R o+rX <runs dir>` with the folder from `COMPARISON_RUNS_HOST_DIR`.
Unreadable runs are answered with state `insufficient_data` and a problem such
as `step-05: cannot read saved run (permission denied)`.

## Inspect the graph

The development stack publishes the Neo4j Browser on `127.0.0.1:7474`. See
[Inspect the graph in the Neo4j Browser](neo4j-browser.md) for the link from
the chat and example queries.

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
