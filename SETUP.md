# SunsetTracker tester setup

Use the prebuilt images to run the demo. Docker checks out the reference code,
runs Graphify, imports the graph into Neo4j and starts the app. The host runs
Ollama. Python, `uv`, Node.js, and npm are only needed for development from source.

## 1. Install the host tools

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

## 2. Set up GitHub access

Use your existing GitHub SSH key and a GitHub account with read access to
`legacy-example-stages` and its `step-06` component repositories for Catalog,
DB2, Frontend Dojo, Monolith and Proxy. Check the read permissions with the
reference organisation if you can open the stage repository but a component fails.

On Linux and macOS, the launcher uses a loaded `ssh-agent` when available.
For example, run `ssh-add ~/.ssh/id_ed25519` once if your agent is running.
PowerShell uses `$HOME/.ssh/id_ed25519` as a read-only mount for the one-shot
ingestion container. Bash can use the same key-file route. Set
`SUNSETTRACKER_SSH_KEY` to the private key's path to select a different key
or to use a specific key when your agent holds several identities. If the
file has a passphrase, enter it at the SSH prompt in the launcher terminal.

With the commands in step 3, Linux containers clone the repositories,
check the pinned component commits, run Graphify and import the graph into
Neo4j. The Git checkout stays in the Docker volume
`sunsettracker-reference-checkout` after shutdown. The next fresh run reuses
it and verifies remote access again. The volume contains a local copy of the
reference code on this Docker host.

## 3. Start from the SunsetTracker repo root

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

## Image tags and troubleshooting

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
Use the root tester launcher for a full run with graph-backed source citations.
