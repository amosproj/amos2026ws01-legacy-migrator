# Graph contract and extended schema

The ingestion record contract in `backend/shared_contracts/records.py` is the
canonical persisted representation. The pipeline emits `CodeGraph` roots,
symbol observations, relationship records, and `GraphContext` metadata directly;
persistence stores those records without translating them into a second node
taxonomy.

Each `CodeGraph` record is scoped to one repository and pinned commit. Its
observation IDs connect the component subgraph to relationship records and to
other component subgraphs in the same snapshot. Source-backed observations use
the shared `SourceSpan` fields: `repoId`, `path`, `commitSha`, `startLine`, and
`endLine`.

Known relationships use `RelationshipType` values. A relationship the
extractor cannot normalize remains a string in `relationshipType`; the record
also retains `originalRelationshipType`, `sourceEdgeId`, the original Graphify
edge, and source evidence when available. Edges without resolvable endpoints
are written to `relationship-issues.jsonl` with their original edge payload.

The ID formulas from the earlier #21 implementation remain available in
`backend/shared_contracts/graph_identity.py`. File IDs include the snapshot,
repository/component key, and normalized path. Entity IDs additionally include
the entity kind and qualified name, with a signature when one is known. These
helpers do not define a separate graph schema.

## Extended knowledge graph context

To assign code facts and architectural relationships to the right project,
migration stage, analysis snapshot, component, and provenance, Neo4j persistence
connects `:Observation` subgraphs to explicit context nodes.

```mermaid
flowchart TD
    P["Project (project_id)"]
    ST["Stage (stage_key, stage_id, step_id)"]
    S["Snapshot (snapshot_id, analysis_id, source_snapshot_id)"]
    ER["ExtractionRun (run_id, coverage_status)"]
    CS["ComponentState (snapshot_id, repo_id, commit_sha)"]
    C["Component (repo_id)"]
    CM["Commit (repo_id, commit_sha)"]
    CG["CodeGraph (snapshot_id, repo_id)"]
    F["File (snapshot_id, file_id, extraction_status)"]
    EV["Evidence (evidence_id, kind, locator)"]
    OBS["Observation (:SymbolObservation / :ExternalSymbolObservation / :UnresolvedSymbolObservation)"]
    DS["Datastore (snapshot_id, datastore_id)"]
    T["Table (snapshot_id, table_id)"]

    P -->|HAS_STAGE| ST
    P -->|HAS_SNAPSHOT| S
    ST -->|SELECTS_SNAPSHOT| S
    S -->|RECORDED_BY| ER
    S -->|HAS_COMPONENT| CS
    S -->|SCOPES| OBS
    S -->|SCOPES| DS
    S -->|SCOPES| T
    S -->|HAS_EVIDENCE| EV
    CS -->|OF_COMPONENT| C
    CS -->|AT_COMMIT| CM
    CS -->|HAS_CODE_GRAPH| CG
    CS -->|HAS_EVIDENCE| EV
    CS -->|BINDS_DATASTORE| DS
    CG -->|HAS_FILE| F
    CG -->|HAS_MEMBER| OBS
    F -->|AT_COMMIT| CM
    F -->|DECLARES| OBS
    F -->|HAS_EVIDENCE| EV
    F -->|BINDS_DATASTORE| DS
    DS -->|STORES| T
    OBS -->|"READS_TABLE / WRITES_TABLE / MAPS_TABLE"| T
    OBS -->|UNKNOWN_DATABASE_ACCESS| DS
    F -->|"INITIALIZES_TABLE / MAPS_TABLE"| T
    F -->|INITIALIZES_DATASTORE| DS
    EV -->|EVIDENCES| OBS
    EV -->|EVIDENCES| DS
    EV -->|EVIDENCES| T
```

### Node labels and uniqueness keys

| Label | Unique identity key | Purpose |
|---|---|---|
| `Project` | `project_id` | System being analyzed; created only when explicitly configured or provided. |
| `Stage` | `stage_key` | Migration stage identity (`stage_id`, `step_id`, optional `ordinal`, `umbrella_ref`, `umbrella_commit_sha`). |
| `Snapshot` | `snapshot_id` | Analysis identity (`snapshot_id` / `analysis_id`, `source_snapshot_id`, digests, coverage summary, `missing_context`). |
| `ExtractionRun` | `run_id` | Concrete extraction or reconciliation attempt, recording explicit coverage counts and diagnostics. |
| `Component` | `repo_id` | Stable component/repository identity shared across snapshots and stages. |
| `ComponentState` | `(snapshot_id, repo_id)` | Component occurrence inside a specific analysis snapshot, with pinned `commit_sha`, optional `origin` / `migration_role`, and coverage. |
| `CodeGraph` | `(snapshot_id, repo_id)` | Extraction subgraph root for one component in a snapshot. |
| `File` | `(snapshot_id, file_id)` | Reconciled file inventory (`file_id = compute_file_id(snapshot_id, repo_id, path)`), with `extraction_status` (`extracted`, `unextracted`, or `observed_only`). |
| `Commit` | `(repo_id, commit_sha)` | Pinned Git revision referenced by `ComponentState` and `File` nodes. |
| `Evidence` | `evidence_id` | Canonical provenance node (`source_span`, `source_file`, `commit`, or `reference` locator) preserving existing `git:...` evidence references. |
| `Observation` | `(snapshot_id, observation_id)` | Existing `:SymbolObservation`, `:ExternalSymbolObservation`, and `:UnresolvedSymbolObservation` nodes and symbol-to-symbol relationships. |
| `Datastore` | `(snapshot_id, datastore_id)` | Snapshot-scoped database endpoint (`db2`, `postgresql`, etc.) or explicit `unresolved` / `ambiguous` / `unsupported` binding, linked via `SCOPES`, `BINDS_DATASTORE`, `STORES`, `INITIALIZES_DATASTORE`, and `UNKNOWN_DATABASE_ACCESS`; see [database-access-extraction.md](database-access-extraction.md). |
| `Table` | `(snapshot_id, table_id)` | Snapshot-scoped database table stored by one `Datastore` (`STORES`), linked via `SCOPES`, `READS_TABLE`, `WRITES_TABLE`, `MAPS_TABLE`, and `INITIALIZES_TABLE`. |

### Stage identity, analysis identity, and missing context

- **Stage identity vs. analysis identity:** `Stage` (`stage_id`, `step_id`, `umbrella_commit_sha`) is separate from `Snapshot` (`snapshot_id` / `analysis_id`, `source_snapshot_id`, `extractor_set_digest`, `extraction_config_digest`) and `ExtractionRun` (`run_id`). Multiple stages can select the same snapshot, and multiple runs can record attempts for the same analysis identity.
- **Explicit extraction coverage:** `ExtractionRun`, `Snapshot`, `ComponentState`, and `File` record coverage explicitly (`complete`, `partial`, or `unknown`, plus `selected_file_count`, `covered_file_count`, `uncovered_file_count`, `skipped_file_count`, `failed_sources`, and `File.extraction_status`). Files in `sources.jsonl` without extracted symbols remain present as `File` nodes with `extraction_status = "unextracted"`.
- **Missing context is never guessed:** Absent `project_id`, `stage_id`, `origin`, `migration_role`, `sources.jsonl`, or `SnapshotIdentity` metadata is omitted rather than fabricated, and recorded explicitly in `missing_context` on `Snapshot`, `ExtractionRun`, and `ComponentState`.
- **Evidence direction:** Context and evidence edges targeting `:Observation` are directed into `:Observation` (`Snapshot -[:SCOPES]-> Observation`, `CodeGraph -[:HAS_MEMBER]-> Observation`, `File -[:DECLARES]-> Observation`, `Evidence -[:EVIDENCES]-> Observation`), preserving existing `:Observation` properties, labels, and symbol-to-symbol relationships without alteration.

## Neo4j persistence and association approach

`Neo4jPersistenceWriter` (`backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py`)
uses declarative `NodeModel`/`EdgeModel`/`UniqueConstraint` schemas and `Neo4jGraphStore`
(`backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j_store.py`)
to support both fresh ingestion/handoff replacement and non-destructive context
association for already-persisted data:

1. **`persist_handoff(handoff, *, context=None)`**: Atomically replaces the
   `:Observation` subgraph and snapshot-scoped context (`ComponentState`,
   `CodeGraph`, `File`, and snapshot context edges) for `handoff.snapshot_id` in
   a single write transaction, while merging shared `Project`, `Stage`,
   `Component`, `Commit`, and `Evidence` nodes via unique constraints. When
   `context` is omitted, a minimal `GraphContext` is derived strictly from the
   observations and relationships present in `handoff`.
2. **`persist_context(context)`**: Idempotently `MERGE`s the extended context
   structure and connects existing `:Observation` nodes for `context.snapshot_id`
   without deleting or altering existing code facts or symbol relationships.
3. **`associate_persisted_snapshot(snapshot_id, ...)`** (exposed via
   `migration_assistant.api.associate_snapshot_context` and the
   `associate-context` CLI): Reads already-persisted `:Observation` nodes,
   relationships, and any existing context hints for `snapshot_id` from Neo4j,
   combines them with optionally supplied manifest/source/project/stage inputs,
   and persists the extended graph structure non-destructively.
4. **`persist_database_access(graph, *, driver=None)`** and
   **`load_database_access(snapshot_id, *, driver=None)`** (exposed via
   `migration_assistant.api`): Additively persist and read `DatabaseAccessGraph`
   records using `DATABASE_CONSTRAINTS` (`datastore_identity`, `table_identity`).
   `query_component_table_access(...)` is available directly on
   `Neo4jPersistenceWriter` / `Neo4jDatabaseWriter` (not on
   `migration_assistant.api`).

### Verifying ownership paths in Neo4j

```cypher
// Ownership path from Project and Stage down to Files and SymbolObservations
MATCH (p:Project)-[:HAS_STAGE]->(st:Stage)-[:SELECTS_SNAPSHOT]->(s:Snapshot)
      -[:HAS_COMPONENT]->(cs:ComponentState)-[:OF_COMPONENT]->(c:Component)
MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph)-[:HAS_FILE]->(f:File)
OPTIONAL MATCH (f)-[:DECLARES]->(obs:Observation)
RETURN p.project_id, st.stage_id, s.snapshot_id, c.repo_id, f.path, f.extraction_status, count(obs) AS symbols;

// Evidence path for an observation
MATCH (ev:Evidence)-[:EVIDENCES]->(obs:Observation {snapshot_id: $snapshot_id})
RETURN obs.observation_id, obs.name, ev.kind, ev.locator;
```
