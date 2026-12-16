# Research: Generate Migration-Aware arc42 Architecture Views (#180)

*Research deliverable for issue [#180](https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/180) · 15 Dec 2026*

## 1. Goal and Scope

Issue **#180** defines how the **Architecture Views** tab in the UI should generate and display **migration-aware arc42 views** for a **selected migration milestone** (for example `step-05` or `step-06`) from analyzed code and configuration—replacing the current hardcoded mocks.

### Required Views
1. **Building Block View, Level 1 (main view):** Components/modules for the selected milestone, visually distinguished by migration status (`legacy`, `new`, `changed in this step`, `removed`), derived from analysis data rather than hand-drawn.
2. **Deployment View (supporting):** Containers, databases, and message brokers represented in the milestone's active configuration.
3. **Context View (supporting):** Actors and neighbouring external systems represented in the available data.

### Non-negotiable Constraints
- **Source attribution:** Every view must pair the diagram with a concise textual explanation citing the relevant code or configuration files.
- **Explicit uncertainty:** When analyzed data does not support a component, relationship, status, or source reference, the UI must communicate that limitation instead of presenting unverified guesses as fact.
- **No `ARCHITECTURE.md` copying:** Hand-made diagrams in `legacy-example-stages/ARCHITECTURE.md` are only reference examples for presentation; they have known errors (see [stage-comparison-research.md](stage-comparison-research.md)) and must never be used as a data source.
- **Out of scope:** Two-stage comparison as a standalone feature (`#131`, `#158`, `#159`, `#161`), validating predefined architectural expectations (`#130`), and manually maintained diagrams.

---

## 2. Current State in the Repository

| Area | Current State | Source |
|---|---|---|
| **Rendering approach (#7)** | Decided on **Mermaid flowchart (`classDef`) + Markdown explanation/table** generated deterministically from a format-neutral JSON view model. | [arc42-view-rendering.md](research-arc42-view-rendering-options/arc42-view-rendering.md) |
| **Frontend UI** | `ViewsInterface.tsx` renders Mermaid SVGs for `context`, `building_block`, and `deployment` with zoom/pan/scroll state, and already reads `comparison` from `useComparison()`. However, it reads `MOCK_ARC42_VIEWS` from `mockData.ts`. | [ViewsInterface.tsx](../frontend/src/components/views/ViewsInterface.tsx), [mockData.ts](../frontend/src/services/mockData.ts) |
| **Frontend types** | `Arc42ViewMetadata` only has `id`, `title`, `section`, `description`, and `mermaidSource`. It lacks milestone identity, migration statuses, source citations, and missing-data notices. | [arc42.ts](../frontend/src/types/arc42.ts) |
| **Shared graph schema** | `GraphNodeType` and `RelationshipType` already define `Project`, `Snapshot`, `Component`, `ComponentState`, `Actor`, `ExternalSystem`, `BoundedContext`, `DeploymentNode`, `MessagingRoute`, `MigrationStatus`, `PROVIDES`, `USES`, `HOSTS`, `STORES`, `PUBLISHES`, `SUBSCRIBES`, `CHANGED`, `STATUS_OF`, and `SOURCED_FROM`. | [records.py](../backend/shared_contracts/records.py) |
| **Extraction & Neo4j pipeline** | Stage-comparison research & integration plan already specify how to extract **active** start scripts, nginx/HTTP routes, Kafka producers/topics/consumers, Db2/Postgres access, and Docker/Compose wiring for `step-05` and `step-06`. | [stage-comparison-research.md](stage-comparison-research.md), [stage-comparison-integration-plan.md](stage-comparison-integration-plan.md) |
| **Backend API** | FastAPI app exposes `/api/health`, `/api/chat`, and `/api/repositories`; no `/api/architecture/...` endpoint exists yet. | [main.py](../backend/app/main.py) |

---

## 3. Knowledge Graph Requirements per View

Building on [stage-comparison-integration-plan.md](stage-comparison-integration-plan.md) (Tickets 2 and 4–7) and [records.py](../backend/shared_contracts/records.py), here is what the graph must provide for a selected `Snapshot` (milestone) and where gaps remain.

### 3.1 Common Milestone Context (from Integration Plan Ticket 2)
- `Project -[:HAS_SNAPSHOT]-> Snapshot` (identifies the milestone, e.g. `step-06`, commit/tag metadata).
- `Snapshot -[:HAS_COMPONENT]-> ComponentState -[:OF_COMPONENT]-> Component`.
- `ComponentState -[:HAS_CODE_GRAPH]-> CodeGraph -[:HAS_FILE]-> File`.
- Every extracted architectural node/edge must carry `SOURCED_FROM` / `SourceSpan` evidence pointing to the active file and line range.

> **Active-only rule:** As established in [stage-comparison-research.md](stage-comparison-research.md#2-what-is-active-per-stage), repositories contain unused Compose files and proxy configs (e.g., `nginx-catalog.conf` vs. `nginx-catalog-native.conf` in `step-06`). Ingestion must only mark components and wiring reachable from the milestone's active start manifest/scripts as active.

### 3.2 Building Block View, Level 1 (Main View)
- **Nodes needed:** Active `Component` / `ComponentState` nodes for the milestone, plus `BoundedContext` (if extracted from domain docs) and datastores/brokers (`Table` / datastore, `MessagingRoute`) referenced by those components.
- **Relationships needed:**
  - HTTP/Proxy calls (`USES` / `PROVIDES` from Proxy/HTTP adapter, Ticket 4).
  - Messaging (`PUBLISHES` / `SUBSCRIBES` via `MessagingRoute` from Kafka adapter, Ticket 5).
  - Persistence (`STORES` / read-write edges from Database adapter, Ticket 6).
- **Migration status derivation (`legacy` | `new` | `changed` | `removed`):**
  - *Single-milestone vs. baseline:* Statuses like `new`, `changed in this step`, and `removed` are **relative to the previous milestone** (or `Project -[:HAS_BASELINE]-> Snapshot`).
  - Derivation rule:
    - `removed`: Present in previous milestone `Snapshot`, absent in selected `Snapshot` (marked as removed/decommissioned in the view, not omitted silently).
    - `new`: Absent in previous milestone `Snapshot`, present in selected `Snapshot`.
    - `changed`: Present in both, and either `ComponentState` has a `CHANGED` relationship / differing commit SHA + code/wiring delta, or its `MigrationStatus` node indicates an active change in this step.
    - `legacy`: Present in both without target-replacement status and unchanged in this step (or explicitly tagged legacy in `ComponentState`).
  - **Gap:** If no prior milestone `Snapshot` exists in Neo4j (e.g. only one milestone was ingested), the backend **must not** guess `new`/`changed`/`removed`—it should fall back to `unknown` / `unverified` status and report the missing baseline in `limitations`.

### 3.3 Deployment View (Supporting)
- **Nodes needed:** `DeploymentNode` (containers, runtime hosts), datastores (Db2, Postgres), and message brokers (Kafka) from the Deployment adapter (Ticket 7).
- **Relationships needed:** `HOSTS` (`DeploymentNode -> ComponentState`), network/port bindings, and container-to-datastore/broker connections.
- **Evidence:** Active start script (`STEPS.md` / manifest), `Dockerfile*`, and `docker-compose*.yml` files.

### 3.4 Context View (Supporting)
- **Nodes needed:** `Actor` (e.g. Customer, Storefront User, Admin) and `ExternalSystem` (external APIs/services outside the system boundary) connected via `USES` / `PROVIDES` to the system's entry points (e.g. `proxy` / `frontend-dojo`).
- **Gap identified:** Tickets 4–7 in [stage-comparison-integration-plan.md](stage-comparison-integration-plan.md) cover internal HTTP, Kafka, DB, and Docker wiring, **but do not yet extract `Actor` or `ExternalSystem` nodes**.
  - **How to handle this honestly:**
    1. Extract known entry-point interfaces (e.g. public nginx routes / UI entrypoints) and any explicitly documented `Actor`/`ExternalSystem` facts from domain Markdown/config if present.
    2. When no `Actor` or `ExternalSystem` nodes exist in Neo4j for the milestone, render the system boundary + discovered entry interfaces and explicitly display a **limitation banner**: *"No actors or external systems were identified in the analyzed code/configuration for this milestone."*

---

## 4. Proposed Backend API and View-Model Contract

Add a deterministic endpoint to [main.py](../backend/app/main.py):

`GET /api/architecture/views?milestone={snapshot_id}&baseline={optional_prev_snapshot_id}`

### Response Shape (extends `Arc42ViewMetadata`)

```typescript
export type MigrationStatusBadge = 'legacy' | 'new' | 'changed' | 'removed' | 'unknown';

export interface ViewSourceReference {
  path: string;
  startLine?: number;
  endLine?: number;
  component?: string;
  commitSha?: string;
}

export interface ViewElementSummary {
  id: string;
  label: string;
  kind: 'component' | 'datastore' | 'broker' | 'deployment_node' | 'actor' | 'external_system';
  status: MigrationStatusBadge;
  sources: ViewSourceReference[];
}

export interface Arc42GeneratedView {
  id: Arc42ViewType; // 'building_block' | 'context' | 'deployment'
  title: string;
  section: string;
  milestoneId: string;
  baselineId?: string | null;
  mermaidSource: string;
  explanation: string;
  elements: ViewElementSummary[];
  sources: ViewSourceReference[];
  limitations: string[]; // Explicit gaps when data is missing or unverified
  isComplete: boolean;
}

export interface MilestoneArchitectureResponse {
  milestoneId: string;
  milestoneLabel: string;
  baselineId?: string | null;
  generatedAt: string;
  views: Arc42GeneratedView[];
}
```

### Deterministic Generation Pipeline
1. **Query Neo4j** for the selected `Snapshot` (and optional previous `Snapshot` for status derivation).
2. **Build format-neutral View Model** (`ViewElementSummary[]` + edges + `limitations[]` + `sources[]`).
3. **Emit Mermaid** deterministically in Python (reusing the `classDef` status styling pattern from [arc42-view-rendering.md](research-arc42-view-rendering-options/arc42-view-rendering.md)):
   - `classDef legacy ...` (amber/slate)
   - `classDef new ...` (green)
   - `classDef changed ...` (blue)
   - `classDef removed ...` (red/dashed)
   - `classDef unknown ...` (neutral gray)
4. **Generate concise explanation** from the structured view model (listing active components, key connections, and citing `sources`—never calling an LLM to invent diagram nodes).

---

## 5. Frontend Integration Plan

In [ViewsInterface.tsx](../frontend/src/components/views/ViewsInterface.tsx):
1. **Milestone selector:** Bind to the selected milestone (or derive from `comparison.target` / a new `GET /api/milestones` list) and display a clear milestone badge in the header.
2. **Replace `MOCK_ARC42_VIEWS`:** Fetch `MilestoneArchitectureResponse` from the backend API with loading, error, and empty states.
3. **Render Explanation & Source Attribution:** Below or beside the Mermaid canvas, render:
   - The `explanation` text.
   - A **Sources** list (`path:line` + component/commit) that links cleanly to source evidence.
   - A **Limitations / Insufficient Data** callout whenever `limitations.length > 0` (e.g. missing baseline snapshot for status diffing, or no actors/external systems extracted for Context View).

---

## 6. Recommended Follow-up Implementation Tickets & Test Plan

| Ticket | Scope | Acceptance Focus |
|---|---|---|
| **A. Backend View-Model & Cypher Query Service** | Query `Snapshot`, `ComponentState`, HTTP/Kafka/DB/Deployment edges, and derive `legacy`/`new`/`changed`/`removed` statuses + `limitations`. | Unit tests with fixture graphs for `step-06` (with `step-05` baseline and without baseline). |
| **B. Deterministic Mermaid Emitter & `/api/architecture/views`** | Convert View Model → Mermaid (`classDef`) + explanation + `sources[]`; expose FastAPI endpoint. | Byte-identical deterministic output tests; status coloring, source attribution, and missing-data tests. |
| **C. Context Extraction (Actors & External Systems)** | Extend ingestion/config parsing to extract `Actor` / `ExternalSystem` where documented, or emit explicit limitation when absent. | Test both populated context and empty-context limitation reporting. |
| **D. Frontend `ViewsInterface` Integration** | Connect `ViewsInterface.tsx` to `/api/architecture/views`, add milestone selector, sources panel, and limitations banner. | Vitest tests in `ViewsInterface.test.tsx` covering loading, error, status display, citations, and missing-data states. |
| **E. Reference Milestone Verification (`step-06`)** | Run full pipeline on `legacy-example-stages` `step-06` (with `step-05` baseline) and document the generated views. | Verified end-to-end screenshot/output in `Documentation/`. |
