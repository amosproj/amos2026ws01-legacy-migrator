# #160 3 - Refactor: Align developer startup configuration

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/160 · Branch: `160-3-refactor-align-developer-startup-configuration` · Base: `develop@be7369f`

<!--
Working state for the developer and coding agents on this ticket.
Created by `python3 scripts/work_package.py start`. Lives only on the feature branch.
Run `python3 scripts/work_package.py finish` before marking the PR ready for review
to print Decisions, Validation log and Noticed, out of scope for the PR description
and remove this file in a signed-off commit (CI warns on Draft PRs and blocks
ready-for-review PRs that still contain .work/).

Rules for agents:
- Read this file at the start of every session. "Ticket" holds a copy of the issue
  description and the work package comment, so you do not need GitHub access.
  Ask the developer whether the issue has changed since it was copied.
- Rewrite "Current state" after every completed step. Do not append to it.
- Append to "Decisions" and "Validation log". Never delete entries.
- Only tick a plan step after a matching Validation log entry exists.
- Put unrelated problems under "Noticed, out of scope" instead of fixing them.
-->

## Ticket

### Issue description

#### User story
1. As a SunsetTracker developer or tester,
2. I want / need one documented way to start the application from the repository root, even when a default local port is occupied,
3. So that I can run the demo or test a locally built image without choosing between different startup stacks or having to stop unrelated services.

#### Acceptance criteria
* The root Bash and PowerShell tester launchers start the application with one command after the prerequisites in `SETUP.md` are met. They fetch the pinned reference repositories inside Docker, reuse the persistent checkout, import the graph and start the application. The same launchers can use a matching pair of locally built images.
* Startup prefers the default local ports. If they are occupied, the launchers choose available ports for the frontend and backend, for Neo4j on native Linux, and for Ollama if the default port is occupied by a different service. Reuse an existing Ollama instance when its API is reachable. Print the actual frontend URL. Chat requests still reach the selected backend when its host port changes.
* Remove the obsolete native backend launchers and their environment example. Remove `docker-compose.graph.yml`, `docker-compose.tester.reference.yml`, and the corresponding startup paths. Keep the documented local image build and standalone Neo4j workflows available while the remaining Compose files are evaluated.
* `SETUP.md` documents prerequisites, the root commands, automatic port selection, and how to use locally built images. Developers can still start or test an individual component directly.
* Verify startup with default ports and with deliberately occupied ports. Confirm that the Catalog chat returns both commit-pinned sources and that stopping the launcher leaves unrelated services and the persistent checkout intact. Record the platforms checked.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153 with a completed `## Refactoring work package` comment.
* A reviewed PR is merged into `develop`. It records the startup and collision checks, the actual endpoints and the observed Catalog source cards on Docker Engine under Linux and Docker Desktop under Windows. Remove any `.work/` tracking file before the PR is marked ready for review.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem

The root tester launchers already run the full ingestion and application flow. `backend/run.sh` and `backend/run.ps1` separately manage Ollama, terminal windows and frontend builds. The tester startup currently fails when a local port is occupied. In particular, changing the backend port alone breaks the published frontend's API calls because its build defaults to `http://localhost:8000`.

#### Behaviour to preserve

* The root Bash and PowerShell launchers use the pinned `step-06` checkout inside Docker, with the existing GitHub SSH authentication and persistent reference volume. A normal run uses the published image pair, and developers can select matching locally built images.
* The Catalog chat returns the Product and Category excerpts and their commit-pinned GitHub links. Preserve streaming and cancellation. Reuse a reachable local Ollama and download the configured model if needed.
* Stop only the services and temporary resources created by the current run. Keep the local build and standalone Neo4j commands available via `docker-compose.yml`.

#### Scope

* Owns the root tester launchers, their Compose wiring, the container frontend's API routing, `SETUP.md` and current developer setup references. Keep the standard ports when available and pass the selected ports through to the affected services and health checks.
* Remove `backend/run.sh`, `backend/run.ps1`, `backend/.env.example`, `docker-compose.graph.yml` and `docker-compose.tester.reference.yml`. Retire the manual export-backed Compose startup and the local-checkout tester argument. Document direct API and frontend commands for development.
* Keep `backend/uv.lock` for Docker builds, CI and SBOM tooling. Installing Docker or Ollama system-wide, changing the ingestion contract, and further merging or renaming the remaining Compose files require separate decisions.

#### Depends on

None. Coordinate the remaining Compose combinations and path checks with #167. PR #154 provides the existing remote checkout path.

#### Validation

* From the repository root, validate the default tester Compose config and the native Linux overlay with `docker compose -f docker-compose.tester.yml -f docker-compose.tester.remote.yml config -q` and the same command with `-f docker-compose.tester.linux.yml` before `config -q`. Run `bash -n run-tester.sh` and parse `run-tester.ps1` with PowerShell.
* Build matching images with `docker compose build backend frontend` and start the root launchers with those images. Test default ports and a second run with the default ports occupied. On native Linux include a conflicting Neo4j port. For Ollama cover reuse of an existing instance and startup on a different port when an unrelated service owns the default.
* Open the printed URL, select `step-06` and ask where the Product and Category endpoints are implemented in the Catalog service. Check both pinned source links and stream output through the frontend. Stop with Ctrl+C and confirm the pre-existing services and reference volume still exist. Review on Windows Docker Desktop as well as native Linux Docker Engine.

#### Risk

Medium. The changes affect the startup sequence and browser-to-backend streaming on two Docker networking setups.

#### Review focus

Confirm that an alternate backend port remains reachable from the frontend, that no credentials are printed, and that cleanup is restricted to the launcher's own project and Ollama process.

## Current state

Status: startup consolidation is on the ticket branch in `4392552`. The current Linux launcher passed end to end with GitHub SSH, a reused checkout and locally built images. The earlier fresh Linux checkout is documented in PR #154.
Next step: confirm that the Catalog chat returns both pinned source links through the Windows fallback URL and that the checkout and unrelated services survive Ctrl+C.
Blockers: Josefina confirmed Windows startup and the port fallback. The chat on the fallback URL, checkout reuse and shutdown checks are still open.

## Plan

- [x] Update the GitHub scope and refresh its copy in this file.
- [x] Remove the native backend launchers, their environment example, and the two retired Compose paths.
- [x] Add port fallback to both root launchers and route browser requests to the selected API. Update the startup guides.
- [x] Exercise port collisions on Linux Docker Engine and validate the bridge proxy.
- [x] Verify Linux GitHub authentication and checkout reuse. PR #154 covers the fresh Linux checkout.
- [x] Verify Windows Docker Desktop startup on the default frontend port and confirm the frontend and API port fallback.
- [x] Confirm both pinned Catalog source links through the fallback URL, checkout reuse and Ctrl+C cleanup on Windows Docker Desktop.
- [x] Fold the always-loaded remote overlay into the tester stack and describe the three test paths.

## Decisions

* 2026-12-06 — Use the root launchers for a full run. Use direct uv and npm commands for individual components. Keep the existing dev Compose build and standalone Neo4j workflow available.
* 2026-12-06 — Remove the local checkout tester argument and manual pre-export Compose overlay. The standard ingestion entry point now always uses the persistent Docker Git checkout.
* 2026-12-06 — Prefer default ports and try nearby free ports. Keep Ollama that is already answering on its default port. Use same-origin `/api` in the built frontend so a backend port change does not require rebuilding the frontend.
* 2026-12-06 — Native Linux keeps loopback-only host networking for the backend and frontend to reach Ollama and each other. Docker Desktop uses the internal Compose network between the app containers. Keep the Linux overlay separate until the networking and CI checks are agreed.
* 2026-12-06 — Keep `backend/uv.lock` for the image build, tests and SBOM. Leave further Compose file merges and a system-wide installer for a separate decision.
* 2026-12-06 — Fold the remote overlay into `docker-compose.tester.yml`. Keep the native Linux network overlay and the development Compose file. Document the three test paths in `SETUP.md` and use the recorded-export runner owned by #163.

## Validation log

* 2026-12-06 — Repo root, GitHub CLI `gh api --method PATCH` against issue #160 and comment 7288608264, then retrieved both bodies. The updated GitHub Markdown matches the local copy, ignoring trailing blank lines.
* 2026-12-06 — Repo root, `bash -n run-tester.sh`, `git diff --check` and `docker compose config -q`. Rendered tester base + remote and tester base + remote + Linux, the latter with port overrides. Checked tracked references to the retired paths.
* 2026-12-06 — Repo root, parsed `run-tester.ps1` with PowerShell in the official Linux PowerShell image. Held port 3000 with a real listener and checked that the function chose 3001, then released it and checked that the preferred port was reused.
* 2026-12-06 — Repo root, `docker build --platform linux/amd64 -t sunsettracker-160-backend:local backend` and the corresponding `sunsettracker-160-frontend:local` build from `frontend`. Both images built. Hadolint passed on both Dockerfiles.
* 2026-12-06 — From `backend/`, `uv run --locked ruff check .`, `uv run --locked ruff format --check .` and `uv run --locked ty check` passed. `uv run --locked pytest tests -q` gave 107 passed, 12 skipped. From `backend/code-ingestion-pipeline/`, `uv run --locked --project .. pytest tests -q` gave 145 passed, 16 skipped. These suites used the existing Python 3.13 environment. The Docker smoke checks used the Dockerfile's Python 3.12. From `frontend/`, `npm test` gave 46 passed and `npm run build` succeeded.
* 2026-12-06 — Repo root, `python3 /tmp/sunsettracker-160/smoke.py`. The temporary harness holds 3000, 8000 and 11434 with local HTTP listeners, and the pre-existing Neo4j held 7687. It invokes the real Bash launcher and supplies an additional Compose file that mounts the local reference checkout as the ingestion input. Fresh Graphify ingestion wrote 754 entities and 1,890 relationships to a disposable database. The selected ports were 3001, 8001, 7688 and 11435. `POST /api/chat` through the printed frontend origin streamed an Ollama answer with `ProductResource.java:28–100` and `CategoryResource.java:17–49` at commit `474422cf156eb9bcce4267578b089a15edcc3733`. Shutdown cleaned up the test project and its Ollama, preserved the existing listeners, and left the checkout volume in place.
* 2026-12-06 — Repo root, `python3 /tmp/sunsettracker-160/reuse.py`. With the same local-ingestion override, the Bash launcher selected frontend port 3000 and API port 8000, used the explicitly configured test Neo4j port 17687, and reused Ollama at 11434. The frontend health response identified `qwen3.5:2b`, and the existing Ollama stayed running after launcher shutdown.
* 2026-12-06 — Repo root, `docker compose -f docker-compose.tester.yml -f docker-compose.tester.remote.yml -f /tmp/sunsettracker-160/bridge-test.yml up --no-build -d --wait backend frontend` in an isolated project with ports 3010/8010. With a mock model and no imported graph in this check, the new frontend served HTML, returned JSON on `/api/health` and streamed `POST /api/chat` through the same origin. This checks the container network, not Windows Docker Desktop or remote ingestion.
* 2026-12-06 — Before the sign-off commit, read the issue and work-package comment with `gh api` and compared them against the copy above. Re-ran `git diff --check`, `bash -n run-tester.sh`, and `docker compose config -q` for dev, tester base + remote, and tester base + remote + Linux. All passed.
* 2026-12-06 — Repo root, compared the normalized JSON from `docker compose config --format json` before and after folding the remote overlay. Both the standard tester config and the native Linux variant produce identical configs with alternate ports. `bash -n` and PowerShell AST parsing also passed.
* 2026-12-06 — Repo root, reran the Linux port-collision smoke test with the consolidated launcher and the temporary local-reference override. The proxy routed chat to the alternate backend port and the streamed answer contained both pinned Catalog citations.
* 2026-12-06 — In a temporary clone, test-merged the follow-up with `origin/develop` (`be7369f`), #157 (`2d15c17`), #163 (`bd6e037`) and #167 (`aa478a5`), individually and in one cumulative merge. All were conflict-free. The merged dev and both tester Compose configs passed validation. In that merged checkout, `uv run --locked python scripts/verify_catalog_neo4j.py` from `backend/` passed 3 tests with no skips. `npm test` from `frontend/` passed 79 tests and `npm run typecheck` passed.
* 2026-12-06 — Repo root at `4392552`, built both images locally and ran `./run-tester.sh` with an unlocked SSH agent. Docker fetched from GitHub using the existing checkout and imported 754 entities and 1,890 relationships. The frontend on 3000 proxied the API on 8000, Neo4j used fallback port 7688, and Ollama on 11434 was reused. The Catalog answer cited `ProductResource.java:28–100` and `CategoryResource.java:17–49` at commit `474422cf156eb9bcce4267578b089a15edcc3733`. Ctrl+C removed the test project and preserved the persistent checkout volume.
* 2026-12-06 — Josefina tested `run-tester.ps1` on Windows Docker Desktop and confirmed the port fallback. The browser on `http://127.0.0.1:3000` showed the API online, a Catalog answer from `qwen3.5:2b` and two source results. The visible card showed `CategoryResource.java:17–49` at commit `474422cf`, and the answer also named `ProductResource.java:28`. In the collision run, PowerShell reported healthy containers and printed `http://127.0.0.1:3001` for the frontend and `http://127.0.0.1:8001` for the API. [Windows screenshots in PR #176](https://github.com/amosproj/amos2026ws01-legacy-migrator/pull/176#issuecomment-7461194994)

## Noticed, out of scope

* Folding the tester stack into `docker-compose.yml` would require a decision about image selection, model defaults, port exposure, and the lifetime of Neo4j and the external checkout volume. The existing dev Compose workflows remain available.
* The #163 testing guide still mentions the removed native backend launchers. The #167 work-package plan still lists the removed Compose overlays in its examples. These are documentation follow-ups for their respective packages. The current configurations to validate are dev Compose, the tester base, and the tester base with the native Linux overlay.
