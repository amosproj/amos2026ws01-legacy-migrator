"""Database access Neo4j persistence adapter (#183).

Reuses ``Neo4jGraphStore`` and shared anchor models (``SNAPSHOT``, ``COMPONENT``,
``COMPONENT_STATE``, ``FILE``, ``EVIDENCE``, ``OBSERVATION``) to persist table,
datastore, and schema bindings (distinguishing confirmed reads/writes from
mapping-only, initialization, or unknown declarations) additively (``replace_props=False``).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any, LiteralString, cast

from neo4j import Driver, ManagedTransaction

from app.graph_schema.models import compute_file_id
from migration_assistant.adapters.outbound.neo4j_models import (
    ALL_CORE_CONSTRAINTS,
    COMPONENT,
    COMPONENT_BINDS_DATASTORE,
    COMPONENT_HAS_EVIDENCE,
    COMPONENT_STATE,
    DATABASE_CONSTRAINTS,
    DATASTORE,
    DATASTORE_STORES_TABLE,
    EVIDENCE,
    EVIDENCES_DATASTORE,
    EVIDENCES_TABLE,
    FILE,
    FILE_BINDS_DATASTORE,
    FILE_HAS_EVIDENCE,
    HAS_COMPONENT,
    OBSERVATION,
    OF_COMPONENT,
    SCOPES_DATASTORE,
    SCOPES_TABLE,
    SNAPSHOT,
    SNAPSHOT_HAS_EVIDENCE,
    TABLE,
)
from migration_assistant.adapters.outbound.neo4j_store import EdgeModel, Neo4jGraphStore
from migration_assistant.application.graph_context import (
    evidence_id_for_locator,
    evidence_locator_for_span,
)
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import (
    DatabaseAccessFact,
    DatabaseAccessGraph,
    DatabaseAccessKind,
    DatastoreBindingContext,
    DatastoreContext,
    Extractor,
    RelationshipType,
    SourceSpan,
    TableContext,
)

SHARED_ANCHORS = (SNAPSHOT, COMPONENT, COMPONENT_STATE, FILE, EVIDENCE, OBSERVATION)

_TABLE_REL_BY_ACCESS_KIND: dict[DatabaseAccessKind, RelationshipType] = {
    "read": RelationshipType.READS_TABLE,
    "write": RelationshipType.WRITES_TABLE,
    "mapping_only": RelationshipType.MAPS_TABLE,
    "init": RelationshipType.INITIALIZES_TABLE,
    "unknown": RelationshipType.UNKNOWN_DATABASE_ACCESS,
}
_DATASTORE_REL_BY_ACCESS_KIND: dict[DatabaseAccessKind, RelationshipType] = {
    "init": RelationshipType.INITIALIZES_DATASTORE,
    "unknown": RelationshipType.UNKNOWN_DATABASE_ACCESS,
}
_ALL_DB_ACCESS_REL_TYPES: tuple[str, ...] = (
    RelationshipType.READS_TABLE.value,
    RelationshipType.WRITES_TABLE.value,
    RelationshipType.MAPS_TABLE.value,
    RelationshipType.INITIALIZES_TABLE.value,
    RelationshipType.INITIALIZES_DATASTORE.value,
    RelationshipType.UNKNOWN_DATABASE_ACCESS.value,
)


def _compact(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {str(k): v for k, v in mapping.items() if v is not None}


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def delete_snapshot_database_facts(tx: ManagedTransaction, snapshot_id: str) -> None:
    """Remove snapshot-scoped Table and Datastore subgraphs without touching code or context."""
    Neo4jGraphStore.delete_nodes(tx, TABLE, where={GraphKey.SNAPSHOT_ID: snapshot_id})
    Neo4jGraphStore.delete_nodes(tx, DATASTORE, where={GraphKey.SNAPSHOT_ID: snapshot_id})


class Neo4jDatabaseWriter:
    """Domain writer for database access facts (#183)."""

    def __init__(
        self,
        driver: Driver,
        *,
        database: str = "neo4j",
        store: Neo4jGraphStore | None = None,
    ) -> None:
        self.driver = driver
        self._store = store or Neo4jGraphStore(driver, database=database)

    def persist_database_access(
        self,
        graph: DatabaseAccessGraph,
        *,
        replace_snapshot_facts: bool = True,
    ) -> None:
        """Persist datastores, tables, bindings, and classified database accesses additively."""
        self._store.ensure_constraints((*ALL_CORE_CONSTRAINTS, *DATABASE_CONSTRAINTS))
        payload = _prepare_database_payload(graph)
        self._store.execute_write(
            _merge_database_tx,
            payload,
            replace_snapshot_facts=replace_snapshot_facts,
        )

    def load_database_access(self, snapshot_id: str) -> DatabaseAccessGraph:
        """Read persisted datastores, bindings, tables, and symbol/file access facts from Neo4j."""
        return _read_database_access(self._store, snapshot_id)

    def query_component_table_access(
        self,
        snapshot_id: str,
        *,
        repo_id: str | None = None,
        datastore_kind: str | None = None,
        access_kinds: Sequence[DatabaseAccessKind] | None = None,
        table_canonical_name: str | None = None,
        resolved_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Query database table access paths with component, symbol, and source evidence."""
        snap_k = GraphKey.SNAPSHOT_ID
        repo_k = GraphKey.REPO_ID
        kind_k = GraphKey.KIND
        akind_k = GraphKey.ACCESS_KIND
        res_k = GraphKey.RESOLUTION_STATUS
        canon_k = GraphKey.CANONICAL_NAME

        rel_union = "|".join(
            [
                RelationshipType.READS_TABLE.value,
                RelationshipType.WRITES_TABLE.value,
                RelationshipType.MAPS_TABLE.value,
                RelationshipType.INITIALIZES_TABLE.value,
                RelationshipType.UNKNOWN_DATABASE_ACCESS.value,
            ]
        )
        query = cast(
            LiteralString,
            f"MATCH (s:{SNAPSHOT.label} {{{snap_k}: $snapshot_id}})"
            f"-[:{HAS_COMPONENT.rel_type}]->(cs:{COMPONENT_STATE.label})"
            f"-[:{OF_COMPONENT.rel_type}]->(c:{COMPONENT.label}) "
            f"MATCH (ds:{DATASTORE.label} {{{snap_k}: $snapshot_id}})"
            f"-[:{DATASTORE_STORES_TABLE.rel_type}]->(t:{TABLE.label} {{{snap_k}: $snapshot_id}}) "
            f"MATCH (src)-[r:{rel_union}]->(t) "
            f"WHERE r.{snap_k} = $snapshot_id AND r.{repo_k} = c.{repo_k} "
            f"AND NOT src:{COMPONENT_STATE.label} "
            f"AND ($repo_id IS NULL OR c.{repo_k} = $repo_id) "
            f"AND ($datastore_kind IS NULL OR ds.{kind_k} = $datastore_kind) "
            f"AND ($access_kinds IS NULL OR r.{akind_k} IN $access_kinds) "
            f"AND ($table_canonical_name IS NULL OR t.{canon_k} = $table_canonical_name) "
            f"AND (NOT $resolved_only OR (r.{res_k} = 'resolved' AND ds.{res_k} = 'resolved')) "
            "RETURN "
            f"c.{repo_k} AS repo_id, "
            "labels(src) AS source_labels, "
            f"src.{GraphKey.OBSERVATION_ID} AS symbol_observation_id, "
            f"src.{GraphKey.NAME} AS source_name, "
            "src.qualified_name AS symbol_qualified_name, "
            f"src.{GraphKey.PATH} AS file_path, "
            "type(r) AS relationship_type, "
            f"r.{akind_k} AS access_kind, "
            f"r.{GraphKey.OPERATIONS} AS operations, "
            f"r.{res_k} AS resolution_status, "
            f"r.{GraphKey.QUERY_NAMES} AS query_names, "
            f"r.{GraphKey.ENTITY_NAMES} AS entity_names, "
            f"r.{GraphKey.EVIDENCE_IDS} AS evidence_ids, "
            f"r.{GraphKey.EVIDENCE_LOCATORS} AS evidence_locators, "
            f"t.{GraphKey.NAME} AS table_name, "
            f"t.{canon_k} AS table_canonical_name, "
            f"ds.{GraphKey.DATASTORE_KEY} AS datastore_key, "
            f"ds.{kind_k} AS datastore_kind, "
            f"ds.{GraphKey.HOST} AS datastore_host, "
            f"ds.{GraphKey.PORT} AS datastore_port, "
            f"ds.{GraphKey.DATABASE_NAME} AS database_name "
            f"ORDER BY c.{repo_k}, t.{canon_k}, r.{akind_k}, r.{GraphKey.RECORD_ID}",
        )
        rows = self._store.query_all(
            query,
            snapshot_id=snapshot_id,
            repo_id=repo_id,
            datastore_kind=datastore_kind,
            access_kinds=list(access_kinds) if access_kinds is not None else None,
            table_canonical_name=table_canonical_name.lower() if table_canonical_name else None,
            resolved_only=resolved_only,
        )
        return [dict(row) for row in rows]


def _prepare_database_payload(graph: DatabaseAccessGraph) -> dict[str, Any]:
    snapshot_id = graph.snapshot_id

    # Gather shared anchor nodes (Component, ComponentState, File, Evidence) referenced by facts.
    repos: set[str] = set()
    files_by_id: dict[str, dict[str, Any]] = {}
    evidences_by_id: dict[str, dict[str, Any]] = {}

    def _register_spans(spans: Iterable[SourceSpan]) -> list[tuple[str, str]]:
        ev_file_pairs: list[tuple[str, str]] = []
        for sp in spans:
            repos.add(sp.repo_id)
            fid = compute_file_id(snapshot_id, sp.repo_id, sp.path)
            files_by_id.setdefault(
                fid,
                {
                    GraphKey.FILE_ID: fid,
                    "props": _compact(
                        {
                            GraphKey.FILE_ID: fid,
                            GraphKey.SNAPSHOT_ID: snapshot_id,
                            GraphKey.REPO_ID: sp.repo_id,
                            GraphKey.PATH: sp.path,
                            GraphKey.NAME: PurePosixPath(sp.path).name,
                            GraphKey.COMMIT_SHA: sp.commit_sha,
                        }
                    ),
                },
            )
            loc = evidence_locator_for_span(sp)
            ev_id = evidence_id_for_locator(loc)
            evidences_by_id.setdefault(
                ev_id,
                {
                    GraphKey.EVIDENCE_ID: ev_id,
                    "props": _compact(
                        {
                            GraphKey.EVIDENCE_ID: ev_id,
                            GraphKey.KIND: "source_span",
                            GraphKey.LOCATOR: loc,
                            GraphKey.REPO_ID: sp.repo_id,
                            GraphKey.COMMIT_SHA: sp.commit_sha,
                            GraphKey.PATH: sp.path,
                            GraphKey.START_LINE: sp.start_line,
                            GraphKey.END_LINE: sp.end_line,
                            GraphKey.START_COLUMN: sp.start_column,
                            GraphKey.END_COLUMN: sp.end_column,
                        }
                    ),
                },
            )
            ev_file_pairs.append((ev_id, fid))
        return ev_file_pairs

    datastore_rows: list[dict[str, Any]] = []
    datastore_ev_edges: list[dict[str, Any]] = []
    file_ev_edges: set[tuple[str, str]] = set()
    comp_ev_edges: set[tuple[str, str]] = set()

    for ds in graph.datastores:
        if ds.repo_id:
            repos.add(ds.repo_id)
        for ev_id, fid in _register_spans(ds.evidence_spans):
            file_ev_edges.add((fid, ev_id))
            datastore_ev_edges.append(
                {
                    GraphKey.EVIDENCE_ID: ev_id,
                    GraphKey.DATASTORE_ID: ds.datastore_id,
                }
            )
        datastore_rows.append(
            {
                GraphKey.DATASTORE_ID: ds.datastore_id,
                "props": _compact(
                    {
                        GraphKey.SNAPSHOT_ID: snapshot_id,
                        GraphKey.DATASTORE_ID: ds.datastore_id,
                        GraphKey.DATASTORE_KEY: ds.datastore_key,
                        GraphKey.KIND: ds.kind,
                        GraphKey.HOST: ds.host,
                        GraphKey.PORT: ds.port,
                        GraphKey.DATABASE_NAME: ds.database_name,
                        GraphKey.CANONICAL_DATABASE_NAME: ds.canonical_database_name,
                        GraphKey.CONTAINER_NAME: ds.container_name,
                        GraphKey.REPO_ID: ds.repo_id,
                        GraphKey.RESOLUTION_STATUS: ds.resolution_status,
                        GraphKey.RESOLUTION_REASON: ds.resolution_reason,
                        GraphKey.RAW_LOCATOR: ds.raw_locator,
                        GraphKey.UNRESOLVED_PLACEHOLDERS: list(ds.unresolved_placeholders),
                        GraphKey.EVIDENCE_IDS: list(ds.evidence_ids),
                        GraphKey.EVIDENCE_LOCATORS: list(ds.evidence_locators),
                        GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                        GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
                    }
                ),
            }
        )

    table_rows: list[dict[str, Any]] = []
    table_store_edges: list[dict[str, Any]] = []
    table_ev_edges: list[dict[str, Any]] = []
    for tbl in graph.tables:
        for ev_id, fid in _register_spans(tbl.evidence_spans):
            file_ev_edges.add((fid, ev_id))
            table_ev_edges.append(
                {
                    GraphKey.EVIDENCE_ID: ev_id,
                    GraphKey.TABLE_ID: tbl.table_id,
                }
            )
        table_rows.append(
            {
                GraphKey.TABLE_ID: tbl.table_id,
                "props": _compact(
                    {
                        GraphKey.SNAPSHOT_ID: snapshot_id,
                        GraphKey.TABLE_ID: tbl.table_id,
                        GraphKey.TABLE_KEY: tbl.table_key,
                        GraphKey.DATASTORE_ID: tbl.datastore_id,
                        GraphKey.DATASTORE_KEY: tbl.datastore_key,
                        GraphKey.NAME: tbl.name,
                        GraphKey.CANONICAL_NAME: tbl.canonical_name,
                        GraphKey.SCHEMA_NAME: tbl.schema_name,
                        GraphKey.NAMING_SOURCE: tbl.naming_source,
                        GraphKey.RESOLUTION_STATUS: tbl.resolution_status,
                        GraphKey.ENTITY_NAMES: list(tbl.entity_names),
                        GraphKey.EVIDENCE_IDS: list(tbl.evidence_ids),
                        GraphKey.EVIDENCE_LOCATORS: list(tbl.evidence_locators),
                        GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                        GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
                    }
                ),
            }
        )
        table_store_edges.append(
            {
                GraphKey.DATASTORE_ID: tbl.datastore_id,
                GraphKey.TABLE_ID: tbl.table_id,
            }
        )

    comp_bind_edges: list[dict[str, Any]] = []
    file_bind_edges: list[dict[str, Any]] = []
    for b in graph.bindings:
        repos.add(b.repo_id)
        for ev_id, fid in _register_spans(b.evidence_spans):
            file_ev_edges.add((fid, ev_id))
            comp_ev_edges.add((b.repo_id, ev_id))
        b_props = _compact(
            {
                GraphKey.RECORD_ID: b.record_id,
                GraphKey.SNAPSHOT_ID: snapshot_id,
                GraphKey.REPO_ID: b.repo_id,
                GraphKey.DATASTORE_ID: b.datastore_id,
                GraphKey.DATASTORE_KEY: b.datastore_key,
                GraphKey.BINDING_NAME: b.binding_name,
                GraphKey.JNDI_NAME: b.jndi_name,
                GraphKey.PERSISTENCE_UNIT: b.persistence_unit,
                GraphKey.RESOLUTION_STATUS: b.resolution_status,
                GraphKey.RESOLUTION_REASON: b.resolution_reason,
                GraphKey.RAW_LOCATOR: b.raw_locator,
                GraphKey.UNRESOLVED_PLACEHOLDERS: list(b.unresolved_placeholders),
                GraphKey.FILE_ID: b.file_ids[0] if len(b.file_ids) == 1 else None,
                "file_ids": list(b.file_ids),
                GraphKey.EVIDENCE_IDS: list(b.evidence_ids),
                GraphKey.EVIDENCE_LOCATORS: list(b.evidence_locators),
                GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
            }
        )
        comp_bind_edges.append(
            {
                GraphKey.REPO_ID: b.repo_id,
                GraphKey.DATASTORE_ID: b.datastore_id,
                GraphKey.BINDING_NAME: b.binding_name,
                "props": b_props,
            }
        )
        for fid in b.file_ids:
            if fid in files_by_id:
                file_bind_edges.append(
                    {
                        GraphKey.FILE_ID: fid,
                        GraphKey.DATASTORE_ID: b.datastore_id,
                        GraphKey.BINDING_NAME: b.binding_name,
                        "props": b_props,
                    }
                )

    # Prepare symbol/file access edges and aggregated ComponentState access edges.
    obs_table_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    file_table_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    obs_ds_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    file_ds_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)

    comp_table_agg: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    comp_ds_agg: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    for acc in graph.accesses:
        repos.add(acc.repo_id)
        for ev_id, fid in _register_spans([acc.source_span, *acc.evidence_spans]):
            file_ev_edges.add((fid, ev_id))
            comp_ev_edges.add((acc.repo_id, ev_id))

        edge_props = _compact(
            {
                GraphKey.RECORD_ID: acc.record_id,
                GraphKey.SNAPSHOT_ID: snapshot_id,
                GraphKey.REPO_ID: acc.repo_id,
                GraphKey.ACCESS_KIND: acc.access_kind,
                GraphKey.OPERATIONS: list(acc.operations),
                GraphKey.RESOLUTION_STATUS: acc.resolution_status,
                GraphKey.RESOLUTION_REASON: acc.resolution_reason,
                GraphKey.DATASTORE_ID: acc.datastore_id,
                GraphKey.DATASTORE_KEY: acc.datastore_key,
                GraphKey.TABLE_ID: acc.table_id,
                GraphKey.TABLE_KEY: acc.table_key,
                GraphKey.OBSERVATION_ID: acc.symbol_observation_id,
                GraphKey.FILE_ID: acc.file_id,
                GraphKey.QUERY_NAMES: list(acc.query_names),
                GraphKey.ENTITY_NAMES: list(acc.entity_names),
                GraphKey.EVIDENCE_IDS: list(acc.evidence_ids),
                GraphKey.EVIDENCE_LOCATORS: list(acc.evidence_locators),
                GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
                **{
                    f"{GraphKey.SPAN_PREFIX}{k}": v
                    for k, v in acc.source_span.model_dump(exclude_none=True).items()
                },
            }
        )

        if acc.table_id is not None:
            rel_type = _TABLE_REL_BY_ACCESS_KIND[acc.access_kind].value
            if acc.symbol_observation_id:
                obs_table_edges[rel_type].append(
                    {
                        GraphKey.OBSERVATION_ID: acc.symbol_observation_id,
                        GraphKey.TABLE_ID: acc.table_id,
                        GraphKey.RECORD_ID: acc.record_id,
                        "props": edge_props,
                    }
                )
            elif acc.file_id:
                file_table_edges[rel_type].append(
                    {
                        GraphKey.FILE_ID: acc.file_id,
                        GraphKey.TABLE_ID: acc.table_id,
                        GraphKey.RECORD_ID: acc.record_id,
                        "props": edge_props,
                    }
                )

            agg_key = (acc.repo_id, rel_type, acc.table_id, acc.resolution_status)
            agg = comp_table_agg.get(agg_key)
            if agg is None:
                comp_table_agg[agg_key] = {
                    "repo_id": acc.repo_id,
                    "rel_type": rel_type,
                    "access_kind": acc.access_kind,
                    "table_id": acc.table_id,
                    "table_key": acc.table_key,
                    "datastore_id": acc.datastore_id,
                    "datastore_key": acc.datastore_key,
                    "resolution_status": acc.resolution_status,
                    "resolution_reason": acc.resolution_reason,
                    "operations": set(acc.operations),
                    "query_names": set(acc.query_names),
                    "entity_names": set(acc.entity_names),
                    "evidence_ids": set(acc.evidence_ids),
                    "evidence_locators": set(acc.evidence_locators),
                }
            else:
                agg["operations"].update(acc.operations)
                agg["query_names"].update(acc.query_names)
                agg["entity_names"].update(acc.entity_names)
                agg["evidence_ids"].update(acc.evidence_ids)
                agg["evidence_locators"].update(acc.evidence_locators)
        else:
            rel_type = _DATASTORE_REL_BY_ACCESS_KIND.get(
                acc.access_kind, RelationshipType.UNKNOWN_DATABASE_ACCESS
            ).value
            if acc.symbol_observation_id:
                obs_ds_edges[rel_type].append(
                    {
                        GraphKey.OBSERVATION_ID: acc.symbol_observation_id,
                        GraphKey.DATASTORE_ID: acc.datastore_id,
                        GraphKey.RECORD_ID: acc.record_id,
                        "props": edge_props,
                    }
                )
            elif acc.file_id:
                file_ds_edges[rel_type].append(
                    {
                        GraphKey.FILE_ID: acc.file_id,
                        GraphKey.DATASTORE_ID: acc.datastore_id,
                        GraphKey.RECORD_ID: acc.record_id,
                        "props": edge_props,
                    }
                )

            agg_key = (acc.repo_id, rel_type, acc.datastore_id, acc.resolution_status)
            agg = comp_ds_agg.get(agg_key)
            if agg is None:
                comp_ds_agg[agg_key] = {
                    "repo_id": acc.repo_id,
                    "rel_type": rel_type,
                    "access_kind": acc.access_kind,
                    "datastore_id": acc.datastore_id,
                    "datastore_key": acc.datastore_key,
                    "resolution_status": acc.resolution_status,
                    "resolution_reason": acc.resolution_reason,
                    "operations": set(acc.operations),
                    "query_names": set(acc.query_names),
                    "entity_names": set(acc.entity_names),
                    "evidence_ids": set(acc.evidence_ids),
                    "evidence_locators": set(acc.evidence_locators),
                }
            else:
                agg["operations"].update(acc.operations)
                agg["query_names"].update(acc.query_names)
                agg["entity_names"].update(acc.entity_names)
                agg["evidence_ids"].update(acc.evidence_ids)
                agg["evidence_locators"].update(acc.evidence_locators)

    comp_table_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (repo_id, rel_type, table_id, res_status), agg in sorted(comp_table_agg.items()):
        rec_id = _sha256_json(
            [snapshot_id, "ComponentTableAccess", repo_id, rel_type, table_id, res_status]
        )
        comp_table_edges[rel_type].append(
            {
                GraphKey.REPO_ID: repo_id,
                GraphKey.TABLE_ID: table_id,
                GraphKey.RESOLUTION_STATUS: res_status,
                "props": _compact(
                    {
                        GraphKey.RECORD_ID: rec_id,
                        GraphKey.SNAPSHOT_ID: snapshot_id,
                        GraphKey.REPO_ID: repo_id,
                        GraphKey.ACCESS_KIND: agg["access_kind"],
                        GraphKey.OPERATIONS: sorted(agg["operations"]),
                        GraphKey.RESOLUTION_STATUS: res_status,
                        GraphKey.RESOLUTION_REASON: agg["resolution_reason"],
                        GraphKey.DATASTORE_ID: agg["datastore_id"],
                        GraphKey.DATASTORE_KEY: agg["datastore_key"],
                        GraphKey.TABLE_ID: table_id,
                        GraphKey.TABLE_KEY: agg["table_key"],
                        GraphKey.QUERY_NAMES: sorted(agg["query_names"]),
                        GraphKey.ENTITY_NAMES: sorted(agg["entity_names"]),
                        GraphKey.EVIDENCE_IDS: sorted(agg["evidence_ids"]),
                        GraphKey.EVIDENCE_LOCATORS: sorted(agg["evidence_locators"]),
                        GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                        GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
                    }
                ),
            }
        )

    comp_ds_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (repo_id, rel_type, datastore_id, res_status), agg in sorted(comp_ds_agg.items()):
        rec_id = _sha256_json(
            [snapshot_id, "ComponentDatastoreAccess", repo_id, rel_type, datastore_id, res_status]
        )
        comp_ds_edges[rel_type].append(
            {
                GraphKey.REPO_ID: repo_id,
                GraphKey.DATASTORE_ID: datastore_id,
                GraphKey.RESOLUTION_STATUS: res_status,
                "props": _compact(
                    {
                        GraphKey.RECORD_ID: rec_id,
                        GraphKey.SNAPSHOT_ID: snapshot_id,
                        GraphKey.REPO_ID: repo_id,
                        GraphKey.ACCESS_KIND: agg["access_kind"],
                        GraphKey.OPERATIONS: sorted(agg["operations"]),
                        GraphKey.RESOLUTION_STATUS: res_status,
                        GraphKey.RESOLUTION_REASON: agg["resolution_reason"],
                        GraphKey.DATASTORE_ID: datastore_id,
                        GraphKey.DATASTORE_KEY: agg["datastore_key"],
                        GraphKey.QUERY_NAMES: sorted(agg["query_names"]),
                        GraphKey.ENTITY_NAMES: sorted(agg["entity_names"]),
                        GraphKey.EVIDENCE_IDS: sorted(agg["evidence_ids"]),
                        GraphKey.EVIDENCE_LOCATORS: sorted(agg["evidence_locators"]),
                        GraphKey.EXTRACTOR_NAME: graph.extractor.name,
                        GraphKey.EXTRACTOR_VERSION: graph.extractor.version,
                    }
                ),
            }
        )

    component_rows = [
        {
            GraphKey.REPO_ID: r,
            "component_props": {GraphKey.REPO_ID: r, GraphKey.KEY: r, GraphKey.NAME: r},
            "state_props": {
                GraphKey.COMPONENT_STATE_ID: f"{snapshot_id}:{r}",
                GraphKey.SNAPSHOT_ID: snapshot_id,
                GraphKey.REPO_ID: r,
            },
        }
        for r in sorted(repos)
    ]

    return {
        GraphKey.SNAPSHOT_ID: snapshot_id,
        "extractor_name": graph.extractor.name,
        "extractor_version": graph.extractor.version,
        "components": component_rows,
        "files": [files_by_id[k] for k in sorted(files_by_id)],
        "evidences": [evidences_by_id[k] for k in sorted(evidences_by_id)],
        "file_ev_edges": [
            {GraphKey.FILE_ID: fid, GraphKey.EVIDENCE_ID: eid} for fid, eid in sorted(file_ev_edges)
        ],
        "comp_ev_edges": [
            {GraphKey.REPO_ID: rid, GraphKey.EVIDENCE_ID: eid} for rid, eid in sorted(comp_ev_edges)
        ],
        "datastores": datastore_rows,
        "datastore_ev_edges": datastore_ev_edges,
        "tables": table_rows,
        "table_store_edges": table_store_edges,
        "table_ev_edges": table_ev_edges,
        "comp_bind_edges": comp_bind_edges,
        "file_bind_edges": file_bind_edges,
        "obs_table_edges": dict(obs_table_edges),
        "file_table_edges": dict(file_table_edges),
        "obs_ds_edges": dict(obs_ds_edges),
        "file_ds_edges": dict(file_ds_edges),
        "comp_table_edges": dict(comp_table_edges),
        "comp_ds_edges": dict(comp_ds_edges),
    }


def _merge_database_tx(
    tx: ManagedTransaction,
    payload: Mapping[str, Any],
    *,
    replace_snapshot_facts: bool = True,
) -> None:
    snapshot_id: str = payload[GraphKey.SNAPSHOT_ID]
    fixed_snap = {GraphKey.SNAPSHOT_ID: snapshot_id}

    if replace_snapshot_facts:
        delete_snapshot_database_facts(tx, snapshot_id)

    # 1. Ensure shared anchor nodes additively (`replace_props=False` preserves #159 properties!).
    Neo4jGraphStore.merge_node(
        tx,
        SNAPSHOT,
        key_values=fixed_snap,
        props={GraphKey.SNAPSHOT_ID: snapshot_id, GraphKey.ANALYSIS_ID: snapshot_id},
        replace_props=False,
    )

    components = payload["components"]
    if components:
        Neo4jGraphStore.merge_nodes(
            tx, COMPONENT, components, props_field="component_props", replace_props=False
        )
        Neo4jGraphStore.merge_nodes(
            tx,
            COMPONENT_STATE,
            components,
            fixed_keys=fixed_snap,
            props_field="state_props",
            replace_props=False,
        )
        Neo4jGraphStore.merge_edges(
            tx,
            HAS_COMPONENT,
            components,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )
        Neo4jGraphStore.merge_edges(
            tx,
            OF_COMPONENT,
            components,
            fixed_source=fixed_snap,
            fixed_edge=fixed_snap,
        )

    files = payload["files"]
    if files:
        Neo4jGraphStore.merge_nodes(
            tx, FILE, files, fixed_keys=fixed_snap, props_field="props", replace_props=False
        )

    evidences = payload["evidences"]
    if evidences:
        Neo4jGraphStore.merge_nodes(
            tx, EVIDENCE, evidences, props_field="props", replace_props=False
        )
        Neo4jGraphStore.merge_edges(
            tx,
            SNAPSHOT_HAS_EVIDENCE,
            evidences,
            fixed_source=fixed_snap,
            fixed_edge=fixed_snap,
        )

    if payload["file_ev_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            FILE_HAS_EVIDENCE,
            payload["file_ev_edges"],
            fixed_source=fixed_snap,
            fixed_edge=fixed_snap,
        )
    if payload["comp_ev_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            COMPONENT_HAS_EVIDENCE,
            payload["comp_ev_edges"],
            fixed_source=fixed_snap,
            fixed_edge=fixed_snap,
        )

    # 2. Merge Datastore and Table nodes and ownership/evidence edges.
    datastores = payload["datastores"]
    if datastores:
        Neo4jGraphStore.merge_nodes(
            tx,
            DATASTORE,
            datastores,
            fixed_keys=fixed_snap,
            props_field="props",
            replace_props=False,
        )
        Neo4jGraphStore.merge_edges(
            tx,
            SCOPES_DATASTORE,
            datastores,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )
    if payload["datastore_ev_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            EVIDENCES_DATASTORE,
            payload["datastore_ev_edges"],
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )

    tables = payload["tables"]
    if tables:
        Neo4jGraphStore.merge_nodes(
            tx, TABLE, tables, fixed_keys=fixed_snap, props_field="props", replace_props=False
        )
        Neo4jGraphStore.merge_edges(
            tx,
            SCOPES_TABLE,
            tables,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )
    if payload["table_store_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            DATASTORE_STORES_TABLE,
            payload["table_store_edges"],
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )
    if payload["table_ev_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            EVIDENCES_TABLE,
            payload["table_ev_edges"],
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
        )

    # 3. Merge BINDS_DATASTORE edges.
    if payload["comp_bind_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            COMPONENT_BINDS_DATASTORE,
            payload["comp_bind_edges"],
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    if payload["file_bind_edges"]:
        Neo4jGraphStore.merge_edges(
            tx,
            FILE_BINDS_DATASTORE,
            payload["file_bind_edges"],
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
            props_field="props",
            replace_props=False,
        )

    # 4. Merge symbol, file, and aggregated ComponentState database access relationships.
    for rel_type, rows in payload["obs_table_edges"].items():
        edge_model = EdgeModel(rel_type, OBSERVATION, TABLE, (GraphKey.RECORD_ID,))
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    for rel_type, rows in payload["file_table_edges"].items():
        edge_model = EdgeModel(rel_type, FILE, TABLE, (GraphKey.RECORD_ID,))
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    for rel_type, rows in payload["obs_ds_edges"].items():
        edge_model = EdgeModel(rel_type, OBSERVATION, DATASTORE, (GraphKey.RECORD_ID,))
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    for rel_type, rows in payload["file_ds_edges"].items():
        edge_model = EdgeModel(rel_type, FILE, DATASTORE, (GraphKey.RECORD_ID,))
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    for rel_type, rows in payload["comp_table_edges"].items():
        edge_model = EdgeModel(
            rel_type,
            COMPONENT_STATE,
            TABLE,
            (GraphKey.SNAPSHOT_ID, GraphKey.RESOLUTION_STATUS),
        )
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
            props_field="props",
            replace_props=False,
        )
    for rel_type, rows in payload["comp_ds_edges"].items():
        edge_model = EdgeModel(
            rel_type,
            COMPONENT_STATE,
            DATASTORE,
            (GraphKey.SNAPSHOT_ID, GraphKey.RESOLUTION_STATUS),
        )
        Neo4jGraphStore.merge_edges(
            tx,
            edge_model,
            rows,
            fixed_source=fixed_snap,
            fixed_target=fixed_snap,
            fixed_edge=fixed_snap,
            props_field="props",
            replace_props=False,
        )


def _spans_from_evidence_map(
    evidence_ids: Sequence[str],
    ev_by_id: Mapping[str, Mapping[str, Any]],
) -> list[SourceSpan]:
    spans: list[SourceSpan] = []
    for eid in evidence_ids:
        ev = ev_by_id.get(eid)
        if not ev:
            continue
        if (
            ev.get(GraphKey.REPO_ID)
            and ev.get(GraphKey.COMMIT_SHA)
            and ev.get(GraphKey.PATH)
            and ev.get(GraphKey.START_LINE)
            and ev.get(GraphKey.END_LINE)
        ):
            spans.append(
                SourceSpan(
                    repo_id=ev[GraphKey.REPO_ID],
                    commit_sha=ev[GraphKey.COMMIT_SHA],
                    path=ev[GraphKey.PATH],
                    start_line=int(ev[GraphKey.START_LINE]),
                    end_line=int(ev[GraphKey.END_LINE]),
                    start_column=ev.get(GraphKey.START_COLUMN),
                    end_column=ev.get(GraphKey.END_COLUMN),
                )
            )
    spans.sort(
        key=lambda sp: (
            sp.repo_id,
            sp.commit_sha,
            sp.path,
            sp.start_line,
            sp.end_line,
            sp.start_column or 0,
            sp.end_column or 0,
        )
    )
    return spans


def _read_database_access(store: Neo4jGraphStore, snapshot_id: str) -> DatabaseAccessGraph:
    snap_k = GraphKey.SNAPSHOT_ID
    ev_rows = store.query_all(
        cast(
            LiteralString,
            f"MATCH (:{SNAPSHOT.label} {{{snap_k}: $snapshot_id}})"
            f"-[:{SNAPSHOT_HAS_EVIDENCE.rel_type}]->(ev:{EVIDENCE.label}) "
            "RETURN properties(ev) AS props",
        ),
        snapshot_id=snapshot_id,
    )
    ev_by_id = {row["props"][GraphKey.EVIDENCE_ID]: dict(row["props"]) for row in ev_rows}

    raw_datastores = store.find_nodes(
        DATASTORE, where={snap_k: snapshot_id}, order_by=GraphKey.DATASTORE_KEY
    )
    raw_tables = store.find_nodes(TABLE, where={snap_k: snapshot_id}, order_by=GraphKey.TABLE_KEY)

    ext_name = "database-access"
    ext_ver = "1.0.0"
    for row in (*raw_datastores, *raw_tables):
        if row.get(GraphKey.EXTRACTOR_NAME):
            ext_name = str(row[GraphKey.EXTRACTOR_NAME])
            ext_ver = str(row.get(GraphKey.EXTRACTOR_VERSION) or "1.0.0")
            break

    datastores = [
        DatastoreContext(
            datastore_id=row[GraphKey.DATASTORE_ID],
            datastore_key=row[GraphKey.DATASTORE_KEY],
            kind=row[GraphKey.KIND],
            host=row.get(GraphKey.HOST),
            port=row.get(GraphKey.PORT),
            database_name=row.get(GraphKey.DATABASE_NAME),
            canonical_database_name=row.get(GraphKey.CANONICAL_DATABASE_NAME),
            container_name=row.get(GraphKey.CONTAINER_NAME),
            repo_id=row.get(GraphKey.REPO_ID),
            resolution_status=row[GraphKey.RESOLUTION_STATUS],
            resolution_reason=row.get(GraphKey.RESOLUTION_REASON),
            raw_locator=row.get(GraphKey.RAW_LOCATOR),
            unresolved_placeholders=list(row.get(GraphKey.UNRESOLVED_PLACEHOLDERS) or ()),
            evidence_spans=_spans_from_evidence_map(row.get(GraphKey.EVIDENCE_IDS) or (), ev_by_id),
            evidence_ids=list(row.get(GraphKey.EVIDENCE_IDS) or ()),
            evidence_locators=list(row.get(GraphKey.EVIDENCE_LOCATORS) or ()),
        )
        for row in raw_datastores
    ]

    tables = [
        TableContext(
            table_id=row[GraphKey.TABLE_ID],
            table_key=row[GraphKey.TABLE_KEY],
            datastore_id=row[GraphKey.DATASTORE_ID],
            datastore_key=row[GraphKey.DATASTORE_KEY],
            name=row[GraphKey.NAME],
            canonical_name=row[GraphKey.CANONICAL_NAME],
            schema_name=row.get(GraphKey.SCHEMA_NAME),
            naming_source=row[GraphKey.NAMING_SOURCE],
            resolution_status=row[GraphKey.RESOLUTION_STATUS],
            entity_names=list(row.get(GraphKey.ENTITY_NAMES) or ()),
            evidence_spans=_spans_from_evidence_map(row.get(GraphKey.EVIDENCE_IDS) or (), ev_by_id),
            evidence_ids=list(row.get(GraphKey.EVIDENCE_IDS) or ()),
            evidence_locators=list(row.get(GraphKey.EVIDENCE_LOCATORS) or ()),
        )
        for row in raw_tables
    ]

    bind_rows = store.query_all(
        cast(
            LiteralString,
            f"MATCH (:{COMPONENT_STATE.label} {{{snap_k}: $snapshot_id}})"
            f"-[r:{COMPONENT_BINDS_DATASTORE.rel_type}]->"
            f"(:{DATASTORE.label} {{{snap_k}: $snapshot_id}}) "
            "RETURN properties(r) AS props "
            f"ORDER BY r.{GraphKey.REPO_ID}, r.{GraphKey.BINDING_NAME}, r.{GraphKey.DATASTORE_KEY}",
        ),
        snapshot_id=snapshot_id,
    )
    bindings = [
        DatastoreBindingContext(
            record_id=p[GraphKey.RECORD_ID],
            repo_id=p[GraphKey.REPO_ID],
            datastore_id=p[GraphKey.DATASTORE_ID],
            datastore_key=p[GraphKey.DATASTORE_KEY],
            binding_name=p[GraphKey.BINDING_NAME],
            jndi_name=p.get(GraphKey.JNDI_NAME),
            persistence_unit=p.get(GraphKey.PERSISTENCE_UNIT),
            resolution_status=p[GraphKey.RESOLUTION_STATUS],
            resolution_reason=p.get(GraphKey.RESOLUTION_REASON),
            raw_locator=p.get(GraphKey.RAW_LOCATOR),
            unresolved_placeholders=list(p.get(GraphKey.UNRESOLVED_PLACEHOLDERS) or ()),
            file_ids=list(p.get("file_ids") or ()),
            evidence_spans=_spans_from_evidence_map(p.get(GraphKey.EVIDENCE_IDS) or (), ev_by_id),
            evidence_ids=list(p.get(GraphKey.EVIDENCE_IDS) or ()),
            evidence_locators=list(p.get(GraphKey.EVIDENCE_LOCATORS) or ()),
        )
        for p in (dict(row["props"]) for row in bind_rows)
    ]

    rel_union = "|".join(_ALL_DB_ACCESS_REL_TYPES)
    acc_rows = store.query_all(
        cast(
            LiteralString,
            f"MATCH (src)-[r:{rel_union}]->(dst) "
            f"WHERE r.{snap_k} = $snapshot_id "
            f"AND NOT src:{COMPONENT_STATE.label} "
            f"AND (dst:{TABLE.label} OR dst:{DATASTORE.label}) "
            f"RETURN properties(r) AS props ORDER BY r.{GraphKey.RECORD_ID}",
        ),
        snapshot_id=snapshot_id,
    )
    accesses: list[DatabaseAccessFact] = []
    for row in acc_rows:
        p = dict(row["props"])
        span_dict = {
            key.removeprefix(GraphKey.SPAN_PREFIX): val
            for key, val in p.items()
            if key.startswith(GraphKey.SPAN_PREFIX)
        }
        primary_span = SourceSpan.model_validate(span_dict)
        ev_spans = _spans_from_evidence_map(p.get(GraphKey.EVIDENCE_IDS) or (), ev_by_id)
        accesses.append(
            DatabaseAccessFact(
                record_id=p[GraphKey.RECORD_ID],
                repo_id=p[GraphKey.REPO_ID],
                access_kind=p[GraphKey.ACCESS_KIND],
                operations=list(p.get(GraphKey.OPERATIONS) or ()),
                resolution_status=p[GraphKey.RESOLUTION_STATUS],
                resolution_reason=p.get(GraphKey.RESOLUTION_REASON),
                datastore_id=p[GraphKey.DATASTORE_ID],
                datastore_key=p[GraphKey.DATASTORE_KEY],
                table_id=p.get(GraphKey.TABLE_ID),
                table_key=p.get(GraphKey.TABLE_KEY),
                symbol_observation_id=p.get(GraphKey.OBSERVATION_ID),
                file_id=p.get(GraphKey.FILE_ID),
                query_names=list(p.get(GraphKey.QUERY_NAMES) or ()),
                entity_names=list(p.get(GraphKey.ENTITY_NAMES) or ()),
                source_span=primary_span,
                evidence_spans=ev_spans or [primary_span],
                evidence_ids=list(p.get(GraphKey.EVIDENCE_IDS) or ()),
                evidence_locators=list(p.get(GraphKey.EVIDENCE_LOCATORS) or ()),
            )
        )

    return DatabaseAccessGraph(
        snapshot_id=snapshot_id,
        extractor=Extractor(name=ext_name, version=ext_ver),
        datastores=datastores,
        bindings=bindings,
        tables=tables,
        accesses=accesses,
    )
