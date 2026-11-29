# SunsetTracker tester setup

Use the prebuilt images to run the mid-project demo. Docker runs the import,
Neo4j, the backend, and the frontend. The host runs Ollama. Python, `uv`,
Node.js, and npm are only needed for development from source.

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

## 2. Choose the reference input

### Bundled export for the Windows demo

The default PowerShell launch loads the bundled `step-06` export. Continue
to [step 3](#3-start-from-the-sunsettracker-repo-root) to start the demo.

### Fresh ingestion from GitHub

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

With the fresh option in step 3, Linux containers clone the repositories,
check the pinned component commits, run Graphify and import the graph into
Neo4j. The Git checkout stays in the Docker volume
`sunsettracker-reference-checkout` after shutdown. The next fresh run reuses
it and verifies remote access again. The volume contains a local copy of the
reference code on this Docker host.

### Use an existing checkout

You can also give the launcher a complete local checkout with the selected
submodules initialised. On Linux and macOS, the launcher looks for
`legacy-example-stages` next to the SunsetTracker checkout when run without arguments.
To prepare that checkout, run this from the directory containing SunsetTracker.

```sh
git clone --recurse-submodules https://github.com/legacy-modernization-example/legacy-example-stages.git
```

For a clone you already have, initialize its submodules if needed.

```sh
git -C legacy-example-stages submodule update --init --recursive
```

Keep the reference checkout in a location Docker Desktop can mount.

## 3. Start from the SunsetTracker repo root

If GitHub Container Registry requires authentication, sign in with
`docker login ghcr.io`.

Linux and macOS

```bash
./run-tester.sh --fresh
# Or use a local checkout:
./run-tester.sh "/path/to/legacy-example-stages"
```

Windows

```powershell
.\run-tester.ps1
# To clone the references and build the graph inside Docker:
.\run-tester.ps1 -Fresh
```

If PowerShell's policy blocks the cloned script, run it in a session with the
[RemoteSigned execution policy](https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_execution_policies).

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\run-tester.ps1
```

The launcher waits for Neo4j and starts the app from the published images after
loading the graph. To use an existing checkout in PowerShell, pass
`-ReferenceSource "C:\Projects\legacy-example-stages"`. Open
<http://localhost:3000> once the frontend starts.
Choose `step-06` and ask **Where are the Product and Category endpoints
implemented in the Catalog service?** Look for source cards for
`ProductResource.java:28` and `CategoryResource.java:17`.

The API is on `localhost:8000` and Ollama is on `localhost:11434`. With Docker
Engine on Linux, the backend uses host networking and Neo4j also listens on
loopback port `7687`. Set `TESTER_NEO4J_PORT` before launch if that port is used
by another local database. On Docker Desktop, Neo4j stays on the internal
Compose network. Stop the launcher with `Ctrl+C` to remove its containers and
temporary data volumes. The persistent Git checkout stays available for the next run.

## Image tags and troubleshooting

The published image tag defaults to `develop`. For a release test, set
`SUNSETTRACKER_IMAGE_TAG` to the tag or `sha-…` published for that release.
Use a matching backend and frontend pair that includes the Graph integration
and this tester setup. For a local build, set both `SUNSETTRACKER_BACKEND_IMAGE`
and `SUNSETTRACKER_FRONTEND_IMAGE` to the already built image names before
running the launcher. [Container builds and publishing](Documentation/containers.md)

| Symptom | What to check |
| --- | --- |
| Windows reports a missing demo export | Update your SunsetTracker checkout to a revision that contains `backend/code-ingestion-pipeline/demo-data/step-06-full`. |
| Reference checkout or a component is missing | Check the path and run the submodule initialization in step 2. |
| Fresh ingestion reports a GitHub access error | Run `ssh -T git@github.com` to identify the account. Check its read access to the named repository, then select its key if needed. |
| Image pull is denied | Sign in to GHCR with access to the team's packages and check the selected tag. |
| Import reports that the Python API or Git is missing | Use a prebuilt backend image that includes the graph pipeline and the tester setup. |
| A port is already in use | Stop the earlier app on port 3000 or 8000. On Linux, you can select a different Neo4j port using `TESTER_NEO4J_PORT`. |

## Development setup

To run the app from source, install [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.12 via `uv python install 3.12`, and [Node.js 22](https://nodejs.org/).
Use `ollama pull qwen3.5:2b` once before using the developer launchers.
The developer launchers are `./backend/run.sh` on Linux and
`.\backend\run.ps1` on Windows. The Windows developer launcher uses
[Windows Terminal](https://learn.microsoft.com/windows/terminal/install) and
[PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-windows).
See the [backend guide](backend/README.md) for commands and tests and the
[ingestion guide](backend/code-ingestion-pipeline/README.md) for manual imports.
