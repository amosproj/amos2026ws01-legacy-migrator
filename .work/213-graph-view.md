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

Status: in progress
Next step: plan step 2
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [ ] 1. Existing behaviour preserved: sidebar list, Back and neighbour selection tests in `ChatInterface.test.tsx` pass unchanged
- [ ] 2. `egoGraph.ts`: pure mapping from the selected symbol and its neighbours to graph elements, with unit tests
- [ ] 3. `EgoGraph.tsx`: Cytoscape.js rendering, loaded on demand, click on a neighbour selects it; tests with a mocked Cytoscape
- [ ] 4. Sidebar: List/Graph switch and a larger graph view; tests
- [ ] 5. Lint, typecheck, tests, build; end-to-end check with images built from this branch

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
