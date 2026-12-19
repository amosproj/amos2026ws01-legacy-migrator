# #213 Graph view

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/213 · Branch: `213-graph-view` · Base: `develop@a3dc409`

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

#### Context

#162 introduced the **View Graph Node** functionality for source references.

The current implementation displays textual information about the corresponding source-code graph entity and its relationships. It does not open a graphical graph view or visually navigate to the selected node.

The expected interaction is to navigate directly from a source reference to the corresponding node in the graphical source-code graph.

#### User story

As an architect or migration analyst,  
I want to open the graphical source-code graph from a source reference and focus the corresponding entity,  
so that I can visually inspect its relationships and dependencies.

#### Expected behavior

* The graphical source-code graph can be opened from a source reference.
* The corresponding entity is selected and visibly highlighted.
* Incoming and outgoing relationships can be inspected.
* If no corresponding graph entity exists, the button remains visible but is disabled or greyed out.

#### Open questions

* Can the existing graph visualization be reused?
* Should the graph open in the current page or in a separate tab?
* Which node properties should be displayed initially?
* How many neighboring nodes or relationship levels should be visible?
* Which pipeline stage currently supplies the Relationships data?
* How should references to external services such as Kafka be represented when no graph entity exists?

#### Related issue

* #162

### Work package (proposal by the industry partner, not yet agreed with the team)

Second step towards #213, independent of `213-neo4j-browser-link`: show the
neighbourhood of the selected node as a graph inside the app.

* Render the selected node and its direct neighbours with Cytoscape.js
  (MIT; already in the bundle as a dependency of Mermaid). The selected node is
  in the centre and highlighted; edges point in their real direction and carry
  the relationship label.
* Clicking a neighbour selects it, like the buttons in the list do today, so
  Back and the history keep working.
* The View Graph Node sidebar gets a switch between the existing list and the
  graph, and a larger view of the graph.
* Data comes from the existing neighbours endpoint; no backend change.

Out of scope: two-hop neighbourhoods (needs a depth parameter in the
neighbours endpoint, separate step), colouring by stage status (#161),
service-level nodes (#181–#184), the disabled button for references without a
graph entity.

## Current state

Status: implemented and verified locally; not pushed
Next step: industry partner decides whether to propose it to the team (comment on #213, then draft PR into develop)
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Existing behaviour preserved: sidebar list, Back and neighbour selection tests in `ChatInterface.test.tsx` pass unchanged
- [x] 2. `egoGraphElements.ts`: pure mapping from the selected symbol and its neighbours to graph elements, with unit tests
- [x] 3. `EgoGraph.tsx`: Cytoscape.js rendering, loaded on demand, click on a neighbour selects it; tests with a mocked Cytoscape
- [x] 4. Sidebar: List/Graph switch and a larger graph view; tests
- [x] 5. Lint, typecheck, tests, build; end-to-end check with images built from this branch

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-19 – Cytoscape.js instead of Mermaid for the graph – the graph needs click-to-select, zoom and drag; Mermaid draws static diagrams and re-lays out on every change. Cytoscape.js (MIT) is already in the bundle as a Mermaid dependency (3.34.4). Rejected: Sigma.js (WebGL, only needed for thousands of nodes), react-force-graph (little layout control), neovis.js (queries Neo4j from the browser with database credentials, last release 2023), Neo4j NVL (own licence, unclear), React Flow (no graph layout).
- 2026-12-19 – Cytoscape is loaded with a dynamic `import()` – the chat does not load it until a graph is shown; Vite puts it in its own chunk, which Mermaid shares.
- 2026-12-19 – The list stays the default view, the graph is a switch – keeps today's behaviour and tests, and the list remains the accessible alternative to the canvas.
- 2026-12-19 – Edge labels use the relationship type (`calls`, `declares member`), not the direction-specific label (`Called by`) – an edge is drawn from source to target, so the type reads correctly along the arrow.
- 2026-12-19 – Concentric layout with `minNodeSpacing: 100` and a start zoom of at most 1.5 – with less spacing, labels of neighbouring nodes overlapped (checked in Chrome with ProductResource, 13 neighbours, and ProductResource.java, 30 neighbours).
- 2026-12-19 – Direct dependency `cytoscape` ^3.34.4, resolved to the 3.34.4 that Mermaid already pulls in – the committed `sbom.spdx.json` and `THIRD_PARTY_NOTICES.md` already list exactly this version, so no SBOM regeneration is needed. A first version raised it to 3.35.1, which would have made both files outdated.
- 2026-12-19 – The pure mapping lives in `egoGraphElements.ts`, not `egoGraph.ts` – next to `EgoGraph.tsx`, a name that differs only in case resolves to the wrong file on case-insensitive file systems (Windows, macOS default).

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-19 – `frontend/`, `npx vitest run src/components/chat` (node:22 container) – 20 passed; existing `ChatInterface.test.tsx` (10) unchanged and green; new `RelationshipSidebar.test.tsx` mocks `cytoscape`.
- 2026-12-19 – `frontend/`, `npm run lint`, `npm run typecheck`, `npx vitest run`, `npm run build` (node:22 container) – clean; 108 tests passed; build ok. The build warning about chunks over 500 kB comes from Mermaid's `elk` chunk and exists on `develop` too.
- 2026-12-19 – `frontend/`, `npm ci`, lint, typecheck, `npx vitest run`, build after pinning cytoscape to the SBOM version (node:22 container) – clean; 108 tests passed; `npm ls cytoscape` shows one copy, 3.34.4.
- 2026-12-19 – End-to-end: images built from this branch (`docker compose ... -f docker-compose.local-reference.yml up -d --build backend frontend`; for the stage list also export `SUNSETTRACKER_UID="$(id -u)" SUNSETTRACKER_GID="$(id -g)"`), step-06 ingested, Chrome – "Where is ProductResource defined?", View Graph Node, Graph: ProductResource with 13 neighbours; Enlarge graph opens the dialog; clicking ProductResource.java selects it (30 neighbours); Back returns. Labels readable after the spacing change.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- 2026-12-19 – With `docker-compose.local-reference.yml` the chat showed "Backend returned HTTP 503: Could not read the reference stage tags: fatal: detected dubious ownership in repository at '/reference-source/.git'". Corrected the same day: not a bug. The stack was started without `SUNSETTRACKER_UID` / `SUNSETTRACKER_GID`, which `Documentation/containers.md` asks for on Linux; the backend ran as UID 10001 and Git refused the checkout owned by UID 1000. Restarted with the host UID: `GET /api/ingestion/stages` returns 200. Possible improvement for the team: Git's message suggests `safe.directory`, while the fix is the UID variables; the backend could recognise "dubious ownership" and point to the docs.
- 2026-12-19 – Two-hop neighbourhoods need a depth parameter in the neighbours endpoint; not part of this branch.
