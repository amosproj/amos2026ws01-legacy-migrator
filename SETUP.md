# SunsetTracker setup and testing

## Choose a test path

| What you want to check | Test path | Prerequisites |
| --- | --- | --- |
| A frontend, API, or ingestion change | [Component tests](#component-tests) | The tools for that component. |
| Neo4j import, graph queries, and chat citations | [Graph-backed chat from a recorded export](#graph-backed-chat-from-a-recorded-export) | Docker, the locked backend environment, and a matching Catalog export. |
| The demo, GitHub checkout, full ingestion, or platform startup | [Full tester run](#full-tester-run) | Docker, Ollama, and GitHub SSH access to the private reference repositories. |

The full tester run performs ingestion on every start. Component tests and the
recorded-export check can run without access to the private reference repositories.

## Full tester run

Use the prebuilt images to run the demo. Docker checks out the reference code,
runs Graphify, imports the graph into Neo4j and starts the app. The host runs
Ollama. The tester needs only the host tools below.

### 1. Install the host tools

| Tool | Linux | macOS | Windows |
| --- | --- | --- | --- |
| Git | [Git download](https://git-scm.com/downloads) | [Git download](https://git-scm.com/downloads) | [Git for Windows](https://git-scm.com/download/win) |
| Docker with Compose | [Docker Engine](https://docs.docker.com/engine/install/) and the [Compose plugin](https://docs.docker.com/compose/install/linux/) or [Docker Desktop](https://docs.docker.com/desktop/setup/install/linux/) | [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) | [Docker Desktop with the WSL 2 backend](https://docs.docker.com/desktop/setup/install/windows-install/) |
| Ollama | [Ollama download](https://ollama.com/download) | [Ollama download](https://ollama.com/download) | [Ollama download](https://ollama.com/download/windows) |
| Shell | Bash and `curl` | Bash and `curl` | PowerShell |

Run Docker in Linux-container mode on Docker Desktop. On Linux, the launcher
can start a systemd-managed Docker service and may prompt for `sudo`. Configure
your user for Docker during installation. The launcher starts local Ollama
when needed and downloads `qwen3.5:2b` on first use.
The published app images use `linux/amd64`. Docker Desktop uses emulation on
Apple Silicon. ARM Linux hosts need AMD64 emulation configured separately.
[Docker multi-platform builds](https://docs.docker.com/build/building/multi-platform/)

### 2. Set up GitHub access

Use your existing GitHub SSH key and a GitHub account with read access to
`legacy-example-stages` and its `step-06` component repositories for Catalog,
DB2, Frontend Dojo, Monolith and Proxy. Check the read permissions with the
reference organisation if you can open the stage repository but a component fails.

On Linux and macOS, the launcher uses a loaded `ssh-agent` when available.
If no identity is loaded, the Bash launcher starts an agent and runs
`ssh-add ~/.ssh/id_ed25519`; enter the passphrase in that terminal. Keep the key
loaded while SunsetTracker is running so the backend can use the forwarded agent
for UI-triggered ingestion.

On Windows, Docker Desktop does not forward the Windows OpenSSH agent to the
Linux containers used by the tester. PowerShell mounts `$HOME/.ssh/id_ed25519`
read-only into the one-shot ingestion container. That container loads the key
into the tester's Linux SSH agent; enter the passphrase in the launcher terminal
if prompted. The agent stays up for UI-triggered ingestion and stops with the
tester. The private key file is never mounted into the backend or copied into
the image or the shared socket volume.

On any platform, set `SUNSETTRACKER_SSH_KEY` to use a different key file. For
example, in PowerShell before running the launcher:

```powershell
$env:SUNSETTRACKER_SSH_KEY = 'C:\Users\you\.ssh\id_ed25519'
```

The tester backend reads `reference-source.yaml` from the image, overrides the
source with the umbrella repository's SSH URL, checks it out in the
`reference-checkout` volume, and writes pipeline outputs under
`/graph-run/ingestion`. The chat's stage-specific publications under
`/graph-run/current` point to these completed runs. These paths and the SSH
socket are configured by Compose; they are not host-side ingestion paths.

With the commands in step 3, Linux containers clone the repositories,
check the pinned component commits, run Graphify and import the graph into
Neo4j. The Git checkout stays in the Docker volume
`sunsettracker-reference-checkout` after shutdown. The next run reuses it,
fetches from GitHub again and regenerates the graph and source export. The
volume contains a local copy of the reference code on this Docker host. A
short-lived root init service assigns the checkout and ingestion-run volumes
to the runtime UID/GID before the startup import. The importer and backend
both use that identity, so Git can reuse the checkout on subsequent starts
without bypassing its ownership checks. The container entrypoint prepares the
runtime account before dropping privileges; OpenSSH needs that account entry
to use the agent. The
launchers use the host UID/GID on Linux and macOS and `1000:1000` on Windows.

The tester still preloads `step-06` during startup. In the app's Query Terminal,
select an available stage and choose **Start ingestion** to run it without
restarting SunsetTracker or using a host-side ingestion command. The UI polls
the job and reports success only after Neo4j persistence and publication of
the stage's matching evidence. Only one ingestion runs at a time because the
stages share the Git checkout and Graphify workspace. The ingestion selector
does not change the active chat comparison. Current chat source lookup is Catalog-specific,
so a stage without Catalog symbols (such as `step-05`) cannot answer the Catalog
suggested queries.

For ingestion without GitHub access, use the [local checkout option for the
development stack](Documentation/containers.md#use-a-local-reference-checkout-without-ssh).

To repeat the containerized API workflow against the running tester, use the
API URL printed by the launcher (and select a stage available to your account):

```bash
BASE_URL=http://127.0.0.1:8000 STEP_ID=step-05 ./scripts/test_container_ingestion.sh
```

The script checks the stage list, starts the same background job used by the
UI, polls until completion, and requires a snapshot ID plus a non-empty entity
count and a valid relationship count. It may take several minutes and re-ingests
the selected stage.

### 3. Start from the SunsetTracker repo root

If GitHub Container Registry requires authentication, sign in with
`docker login ghcr.io`.

Linux and macOS

```bash
./run-tester.sh
```

Windows

```powershell
.\run-tester.ps1
```

If PowerShell's policy blocks the cloned script, run it in a session with the
[RemoteSigned execution policy](https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_execution_policies).

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\run-tester.ps1
```

Open the URL printed by the launcher once the frontend starts.
Choose `step-06` and ask **Where are the Product and Category endpoints
implemented in the Catalog service?** Look for source cards for
`ProductResource.java:28` and `CategoryResource.java:17`.

The frontend prefers port `3000` and the API prefers `8000`. The launcher
tries nearby free ports if either is occupied. Requests from the frontend reach
the API through the printed frontend address. Ollama is reused when its API is
reachable on `11434`. If another service occupies that port, the launcher starts
Ollama on a free port. With native Docker Engine on Linux, Neo4j prefers the
loopback port `7687` or the port set by `TESTER_NEO4J_PORT`, with the same
automatic fallback. On Docker Desktop, Neo4j stays on the internal Compose network.

Stop the launcher with `Ctrl+C` to remove its containers and temporary data
volumes. The persistent Git checkout and any Ollama instance already running
when the launcher started stay available for the next run.

### Image tags and troubleshooting

The published image tag defaults to `develop`. For a release test, set
`SUNSETTRACKER_IMAGE_TAG` to the tag or `sha-…` published for that release.
Use a matching backend and frontend pair that includes the graph integration
and the frontend API proxy. For a PR checkout, build both images locally from
the repository root with `docker compose build backend frontend`, then select
them in the same terminal before starting the launcher.

Linux and macOS

```bash
SUNSETTRACKER_BACKEND_IMAGE=ghcr.io/amosproj/amos2026ws01-legacy-migrator-backend:latest \
SUNSETTRACKER_FRONTEND_IMAGE=ghcr.io/amosproj/amos2026ws01-legacy-migrator-frontend:latest \
./run-tester.sh
```

Windows

```powershell
$env:SUNSETTRACKER_BACKEND_IMAGE = 'ghcr.io/amosproj/amos2026ws01-legacy-migrator-backend:latest'
$env:SUNSETTRACKER_FRONTEND_IMAGE = 'ghcr.io/amosproj/amos2026ws01-legacy-migrator-frontend:latest'
.\run-tester.ps1
```

[Container builds and publishing](Documentation/containers.md)

| Symptom | What to check |
| --- | --- |
| Reference ingestion reports a GitHub access error | Run `ssh -T git@github.com` to identify the account. Check its read access to the named repository, then select its key if needed. |
| Image pull is denied | Sign in to GHCR with access to the team's packages and check the selected tag. |
| Import reports that the Python API or Git is missing | Use a prebuilt backend image that includes the graph pipeline and the tester setup. |
| The usual frontend URL shows a different application | Use the address printed by the launcher. A port conflict can change the address. |
| The frontend image needs the runtime API proxy | Build both images from this checkout or select a published pair that includes the proxy. |

## Development setup

For backend work, install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Python 3.12 via `uv python install 3.12`. From the repository root, start
the API with the built-in mock provider.

```sh
cd backend
uv sync --locked
uv run --locked uvicorn app.main:app --reload
```

For frontend work, install [Node.js 22](https://nodejs.org/) and open another
terminal at the repository root.

```sh
cd frontend
npm ci
npm run dev
```

See the [backend guide](backend/README.md) for model settings and API tests and
the [ingestion guide](backend/code-ingestion-pipeline/README.md) for manual imports.

### Component tests

Run the suite for the component you changed. Use the corresponding working directory.

| Component | Working directory | Command |
| --- | --- | --- |
| Frontend | `frontend/` | `npm test` after `npm ci` |
| Backend API | `backend/` | `uv run --locked pytest tests -q` |
| Ingestion and extraction | `backend/code-ingestion-pipeline/` | `uv run --locked --project .. pytest tests -q` |

The ingestion suite uses temporary local Git repositories for the normal checks.
Optional tests against a real checkout or Neo4j list their prerequisites in the
[ingestion test guide](backend/code-ingestion-pipeline/README.md#tests).
For a manual frontend and API smoke test with the mock model, use
`docker compose up --build` from the repository root.
[Container guide](Documentation/containers.md#build-from-source) · To start an
ingestion from that stack's UI, forward an SSH agent as described in
[Ingestion from the UI](Documentation/containers.md#ingestion-from-the-ui).

## Graph-backed chat from a recorded export

Use this path when changing graph persistence, symbol queries, source lookup, or
chat citations. An existing Catalog export lets you reuse the result of extraction.
The snapshot identity, entities, relationships and sources must come from the
same generated run.

For a checkout that includes the [Catalog integration check from #163](https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/163),
run this command from `backend/`.

```sh
uv run --locked python scripts/verify_catalog_neo4j.py
```

The check imports its recorded fixture into a disposable Neo4j and uses a mock
model to check both commit-pinned citations and the stale-revision error.

To try your own existing export, start a dedicated test Neo4j and configure
its [connection settings](backend/code-ingestion-pipeline/README.md#neo4j-connection).
Run the import from `backend/`, substituting your export folder.

```sh
uv run --locked persist-handoff --handoff-dir "/path/to/catalog-export"
```

Set `GRAPH_RUN_DIR` to that folder before starting the API with the same Neo4j
settings. Open the development frontend, select `step-06`, and ask the Catalog
question from the [full tester run](#3-start-from-the-sunsettracker-repo-root).
See the [backend configuration](backend/README.md#configuration) for environment
settings.
