# Stage comparison pipeline integration plan

## 1 Purpose

[Stage comparison research](stage-comparison-research.md) identifies what must be
extracted to compare relationships, dependencies, database access and deployment
configuration between migration stages. Sections 3a–3d describe the relevant
patterns in the reference system and provide evidence for their interpretation.

This plan consolidates that research into implementation work: integrate code
ingestion into the application, add graph context, connect the existing
comparison to the frontend, and implement one adapter ticket for each research
topic: proxy/HTTP, Kafka, database and deployment. The initial acceptance target
is `step-05` and `step-06`; adapters support the patterns used in those stages
and report unsupported inputs explicitly. Additional stages can extend them
later.

Ingestion and comparison must run through the containerized application. The
frontend is served by its container; backend ingestion/comparison executes in
application containers and uses the Neo4j container for persistence and reads.
A browser action must not require a separate host-side ingestion, comparison or
manual graph-import command.

## 2 Proposed pipeline

**Status:** 🟢 **Implemented** · 🟡 **Partly implemented** · 🔴 **New work**.
The final row summarizes the architectural extraction covered by research
sections 3a–3d; schema alignment is required as described in section 3.

| Pipeline stage and status | Integration point | Types of files read | Nodes created or enriched | Relationships and metadata produced |
|---|---|---|---|---|
| **1 Select the stage and load its sources** — 🟡 | **Ticket 1.** Add/adapt the frontend step input and ingestion action; call the existing loader through a backend endpoint inside the container. | `stage.json`, `.gitmodules`, selected component and umbrella files, startup selection. | Source metadata for later `File`, `Component` and snapshot records. | Pinned revisions, selected stage/component membership and extraction coverage. |
| **2 Establish the analysis context** — 🔴 | **Ticket 2.** Create the project/component/snapshot context around the existing ingestion metadata. | Loaded manifests, configuration and Git metadata. | `Project`, `Component`, `ComponentState`, `Snapshot`, `ExtractionRun`. | `HAS_SNAPSHOT`, `HAS_COMPONENT`, `OF_COMPONENT`, `RECORDED_BY`, `SCOPES`; stage-to-snapshot selection and source revisions. |
| **3 Extract and normalize component code** — 🟢 | **Ticket 1 integration.** Reuse Graphify plus normalization and the existing Neo4j persistence path; expose the completed result to the frontend. | Supported code, principally `*.java` and `*.js`. | Existing symbol observations and per-repository `CodeGraph` records. | Existing `CALLS`, `IMPORTS`, `REFERENCES`, declaration/inheritance relationships and source evidence. |
| **4 Attach code to its project and component context** — 🔴 | **Ticket 2.** Connect new or already persisted code to the context graph. | Persisted code facts and their source/revision metadata. | Context nodes, `CodeGraph`, `File` and existing symbols. | `HAS_CODE_GRAPH`, `HAS_FILE`, `DECLARES` and component/snapshot ownership. |
| **5 Find component relationships** — 🟡 | **Tickets 4–7.** Parse and resolve the wiring covered in [research sections 3a–3d](stage-comparison-research.md#3-extraction-rules), then write through the Neo4j layer. | Code, scripts, Dockerfiles, Compose, nginx, runtime configuration and SQL. | Proposed routes/endpoints, topics, datastores (`#183` implemented) and deployments, linked to existing components and symbols. | HTTP forwarding, publishing/subscribing, typed database access (`READS_TABLE`, `WRITES_TABLE`, `MAPS_TABLE`, `INITIALIZES_TABLE`, `INITIALIZES_DATASTORE`, `UNKNOWN_DATABASE_ACCESS`, `BINDS_DATASTORE`, `STORES`) and deployment dependencies, with evidence and unresolved bindings. |

Here, **adapter/extractor means a parser that reads source or configuration
files and turns their information into graph representations: typed nodes,
relationships and source evidence**. Graphify plus normalization is the existing
adapter for code files. The new proxy/HTTP, Kafka, database and deployment
adapters perform the same role for the information described in research
sections 3a–3d.

The pipeline checks out the components, then runs the adapters in sequence.
Each adapter receives the previous stage's accumulated graph and the shared
source files, revision metadata and project/snapshot context. It parses the
relevant files, connects its findings to existing nodes, persists the additions
through the Neo4j writer, and hands the enriched graph and context to the next
adapter. Each newly registered adapter adds another stage to this pipeline.

```mermaid
flowchart LR
    GIT["Component checkout"] --> CODE["Graphify + normalization<br/>Persist code graph"]
    CODE --> PROXY["Proxy / HTTP<br/>Enrich + persist"]
    PROXY --> KAFKA["Kafka<br/>Enrich + persist"]
    KAFKA --> DATABASE["Database<br/>Enrich + persist"]
    DATABASE --> DEPLOYMENT["Deployment<br/>Enrich + persist"]
```

Each arrow hands the accumulated graph and shared context to the next stage,
after the current stage's writes to Neo4j succeed. All persistence in the diagram
goes through the same
[`Neo4jPersistenceWriter`](../backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py).
It owns Cypher, database connections and transactions; the parsers only produce
graph records and call the persistence layer.

[`PipelineService.run`](../backend/code-ingestion-pipeline/src/migration_assistant/application/pipeline.py),
reached through
[`ingest_step`](../backend/code-ingestion-pipeline/src/migration_assistant/api.py),
owns execution order, adapter registration and the shared context. The entire
flow runs inside the containerized application, triggered from the frontend.

Enrichment preserves the existing code graph and all previous adapters' facts.
The current whole-snapshot replacement behavior must be extended to support
these incremental writes. Missing bindings remain explicit unresolved
references, with source evidence.

This pipeline placement and its interfaces may need to be revisited after the
refactoring sprint. The separation between extraction and Neo4j persistence
remains the intended ownership boundary.

## 3 Alignment with the code graph schema

The existing code graph schema must not be violated or corrupted by introducing
the proposed architectural nodes and relationships. Its existing entity
meanings, code ownership and evidence guarantees must remain valid.

Each new extractor introduces additional types of nodes and relationships.
Updating the graph schema to include those types is part of that extractor's
implementation.

The canonical schema, enums and record contracts must be reviewed, changed and
extended to include the agreed new concepts before their implementation. The
architectural concepts above are proposals, not permission to bypass those contracts.
This applies to the
[shared records](../backend/shared_contracts/records.py),
[generated project schema](../backend/schemas/project-contract.schema.json)
and [architecture contract](architecture/architecture-contract.md).

## 4 Proposed tickets

There are seven tickets: three application/context/comparison integrations and
four topic adapters. Ticket numbers below identify work in this plan, not
existing GitHub issue numbers. Frontend comparison inputs from
[ticket #97](https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/97)
are already implemented and must be reused.

| Ticket | Title | Scope and acceptance | Blocked by |
|---|---|---|---|
| **1** | **Integrate ingestion into the containerized app** | Add/adapt a frontend step input and ingestion action. Call a backend endpoint that runs the existing loader → Graphify → normalization → Neo4j persistence flow inside the application container, using the configured reference source. Include required dependencies, configuration and writable container paths. Show running, success and failure states; success means code facts are written to Neo4j. Verify the UI/API-triggered path against the container stack without a separate host ingestion/import command. | **Nothing.** |
| **2** | **Wire project, component and snapshot context** | Create `Project`, `Snapshot`, component/state and required ownership/evidence nodes; connect them to existing code graphs, files and symbols. Support new analyses and already persisted data. Include the agreed schema/persistence extensions and writes that preserve existing facts. Keep stage identity, analysis identity and extraction coverage explicit. Verify the ownership paths by reading the graph, independently of ticket 1. | **Nothing.** |
| **3** | **Connect the existing comparison to the frontend and Neo4j** | Reuse the frontend inputs already implemented in #97 and the current comparison code. Wire frontend → backend → graph-backed comparison → Neo4j → structured result → frontend through the container stack. Display earlier/later stages, component and supported relationship/configuration changes, source evidence and unavailable/insufficient data. Replace mock results and avoid requiring host run-directory paths. Verify step-05/06 using actual persisted reference data. | **Nothing; #97 inputs already exist.** |
| **4** | **Parse and persist proxy and HTTP connections** | Implement research **3a**: selected nginx routing, Java handlers/context roots and the observed HTTP callers. Resolve the connections to existing component/symbol nodes and write through the Neo4j layer. Verify Catalog routing changes between step-05/06 and preserve unsupported or unresolved cases. | **2.** |
| **5** | **Parse and persist Kafka connections** | Implement research **3b**: producer/consumer code and messaging configuration. Resolve broker/topic bindings, connect existing symbols and persist through the Neo4j layer. Verify the step-06 Catalog → Kafka → monolith path and retain Catalog's self-subscription. | **2.** |
| **6** | **Parse and persist database access** — 🟡 (`#183` implemented; synthetic fixtures for monolith/Db2/dojo/Compose) | Implement research **3c**: mappings, queries, supported access operations and database/environment bindings. Resolve the correct datastore and persist through the Neo4j layer. Verify monolith product access on Db2 and Catalog updates on Postgres; distinguish mapping-only, initialization and unknown access. See [database-access-extraction.md](graph-schema/database-access-extraction.md). | **2.** |
| **7** | **Parse and persist deployment wiring** | Implement research **3d**: the selected startup scripts, Dockerfiles, Compose definitions and relevant runtime settings. Resolve images, containers, networks and port/environment bindings to components, then persist through the Neo4j layer. Verify the new step-06 deployments and retain the configured port mismatch. | **2.** |

Tickets 1 and 2 can proceed independently. Ticket 3 uses the existing comparison
implementation and frontend inputs; analyzed snapshots are required test data.
Tickets 4–7 are blocked only by ticket 2 and can then proceed in parallel. Each
owns any supporting parsing needed for its research topic; shared format and
lookup helpers are implementation details, not extra tickets or sibling-topic
blockers. Unresolved cross-topic references remain explicit and can be resolved
as additional facts become available.

Each topic ticket includes a parse → Neo4j persistence → graph read test with
source evidence, repeatable output and unsupported/missing inputs. Writes must
preserve existing code, context and other topic facts. Fixtures may use
stage-specific expected values; extraction and resolution logic must not
hardcode stage names or their expected answers.
