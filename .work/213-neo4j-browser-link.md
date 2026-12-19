# #213 Neo4j browser link

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/213 · Branch: `213-neo4j-browser-link` · Base: `develop@a3dc409`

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

First step towards #213: reuse the Neo4j Browser as the graphical view until an
in-app graph view exists. Scope of this branch:

* Publish the Neo4j Browser of the development stack on `127.0.0.1` only.
* Add **Open in Neo4j Browser** to the View Graph Node sidebar. The link opens
  the Browser with the connection and a read-only Cypher query for the selected
  node and its direct neighbours prefilled.
* Show the link only when the backend has `NEO4J_BROWSER_URL` configured, so
  stacks where the web browser cannot reach Neo4j (tester on Docker Desktop)
  do not show a broken link.
* Document the link and example Cypher queries.

Out of scope: the in-app graph view (#213, separate branch), service-level
edges (#181–#184), stage comparison (#161).

## Current state

Status: implemented and verified locally, including tab reuse; not pushed
Next step: industry partner decides whether to propose it to the team (comment on #213, then draft PR into develop)
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Existing behaviour preserved: neighbours endpoint and sidebar tests pass unchanged; the sidebar still has no link without configuration (existing assertion in `ChatInterface.test.tsx`)
- [x] 2. Verify the Browser URL parameters (`dbms`, `cmd=edit`, `arg`) against Neo4j 2026.10.2
- [x] 3. Backend: `app/graph_browser.py` builds the link; optional `graphBrowserUrl` in the neighbours response when `NEO4J_BROWSER_URL` is set
- [x] 4. Frontend: parse `graphBrowserUrl` (http/https only), show the link in `RelationshipSidebar.tsx`
- [x] 5. Compose: loopback port 7474 and default `NEO4J_BROWSER_URL` in `docker-compose.yml`; tester files unchanged
- [x] 6. Docs: `Documentation/neo4j-browser.md`, links from `containers.md` and the backend configuration table
- [x] 7. End-to-end check with images built from this branch

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->
- 2026-12-18 – The backend returns the complete link in the neighbours response instead of the frontend building it – the Browser and Bolt addresses depend on the deployment, and the published frontend image has no runtime configuration; the Cypher query is unit-tested in Python. Rejected: a separate config endpoint (extra request), deriving the URL from `window.location` (wrong for changed ports and for the tester stack).
- 2026-12-18 – Link only when `NEO4J_BROWSER_URL` is an http(s) URL; the frontend also accepts only http(s) – a configured value must never inject another URL scheme into an `href`.
- 2026-12-18 – Port 7474 bound to `127.0.0.1` – the Browser is a local inspection tool; Bolt on 7687 is already published by the development stack.
- 2026-12-19 – The link names the node ("Open ProductResource in Neo4j Browser") – in a test the partner opened CategoryResource repeatedly because the second source card was below the fold; the label shows which node opens.
- 2026-12-19 – Reuse one named Browser tab via `window.open(url, 'sunsettracker-neo4j-browser')` and keep the opener – each new tab needs a new Neo4j sign-in. Tested in Chrome: with `rel="noopener"` or after clearing `tab.opener`, the named lookup fails and every click opens a new tab; after clearing the opener the app may not navigate the tab either (SecurityError). Keeping the opener lets the Browser page reach `window.opener`; acceptable because the Browser is served by the same local stack. Plain clicks only; modified clicks and blocked pop-ups fall back to the anchor (`_blank`, `noopener`).
- 2026-12-19 – No auto-run – Neo4j Browser 2026.11 accepts only `edit`, `param` and `params` as URL commands (checked in its bundle), so the user still presses Run or Ctrl+Enter.
- 2026-12-18 – Tester compose files unchanged – Docker Desktop keeps Neo4j on the internal network, so a link there could not connect.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->
- 2026-12-18 – `backend/` `uv run --locked pytest -q` – 363 passed, 42 skipped – no Neo4j or GitHub needed
- 2026-12-18 – `backend/` `uv run --locked ruff check app tests`, `uv run --locked ty check` – clean
- 2026-12-18 – `frontend/` in `node:22`: `npm ci && npm run lint && npm run typecheck && npm test && npm run build` – lint and typecheck clean, 101 tests passed, build ok
- 2026-12-18 – repo root `docker compose -f docker-compose.yml config` with default, empty `NEO4J_BROWSER_URL` and `NEO4J_HTTP_PORT=17474` – URL and port follow the variables; empty value disables the link
- 2026-12-18 – images built from this branch, `docker compose -f docker-compose.yml -f docker-compose.local-reference.yml up -d`, UI ingestion of step-06 (754 entities, 1890 relationships), chat "Where is ProductResource defined?", View Graph Node, Open in Neo4j Browser – Browser opens with connection and query prefilled; after sign-in the query shows ProductResource with 11 neighbours – LLM via an OpenAI-compatible gateway; local reference checkout instead of SSH
- 2026-12-18 – every example query in `Documentation/neo4j-browser.md` run against the step-06 graph with `cypher-shell` – all return rows except the cross-repository query, which is empty as documented

- 2026-12-19 – `frontend/` in `node:22`: lint, typecheck, `npm test` – clean, 101 passed (new assertions for label, named tab and `window.open`)
- 2026-12-19 – rebuilt frontend image, Chrome: question "Where are the Product and Category endpoints…", View Graph Node on CategoryResource, open link, sign in; View Graph Node on ProductResource, open link – no new tab; the existing tab shows the ProductResource query and stays signed in as `neo4j`

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
- The step-06 graph has no relationships between repositories, so the Browser cannot show coupling between components yet (#181–#184).
- `ProductResource` exists as a class in three repositories (catalog, monolith, frontend-dojo); a name-based example query returns all three.
