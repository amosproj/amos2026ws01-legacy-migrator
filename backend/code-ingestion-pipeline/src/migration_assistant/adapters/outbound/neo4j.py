"""Persist observation, relationship, and context facts and reconstruct them on read."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, LiteralString

from neo4j import Driver, ManagedTransaction

from migration_assistant.adapters.outbound.neo4j_store import (
    OBSERVATION_LABEL,
    EdgeModel,
    Neo4jGraphStore,
    NodeModel,
    UniqueConstraint,
)
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.sources import SourceFile
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    GraphContext,
    GraphNodeType,
    RelationshipFact,
    RelationshipType,
    SnapshotIdentity,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)

type EntityFact = (
    SymbolObservationFact | ExternalSymbolObservationFact | UnresolvedSymbolObservationFact
)

_FACT_TYPES: dict[LiteralString, type[EntityFact]] = {
    "SymbolObservation": SymbolObservationFact,
    "ExternalSymbolObservation": ExternalSymbolObservationFact,
    "UnresolvedSymbolObservation": UnresolvedSymbolObservationFact,
}

# Declarative graph schema (labels, identity keys, edges, and uniqueness constraints).
OBSERVATION = NodeModel(OBSERVATION_LABEL, (GraphKey.SNAPSHOT_ID, GraphKey.OBSERVATION_ID))
PROJECT = NodeModel(GraphNodeType.PROJECT, (GraphKey.PROJECT_ID,))
STAGE = NodeModel(GraphNodeType.STAGE, (GraphKey.STAGE_KEY,))
SNAPSHOT = NodeModel(GraphNodeType.SNAPSHOT, (GraphKey.SNAPSHOT_ID,))
EXTRACTION_RUN = NodeModel(GraphNodeType.EXTRACTION_RUN, (GraphKey.RUN_ID,))
COMPONENT = NodeModel(GraphNodeType.COMPONENT, (GraphKey.REPO_ID,))
COMPONENT_STATE = NodeModel(GraphNodeType.COMPONENT_STATE, (GraphKey.SNAPSHOT_ID, GraphKey.REPO_ID))
CODE_GRAPH = NodeModel(GraphNodeType.CODE_GRAPH, (GraphKey.SNAPSHOT_ID, GraphKey.REPO_ID))
FILE = NodeModel(GraphNodeType.FILE, (GraphKey.SNAPSHOT_ID, GraphKey.FILE_ID))
COMMIT = NodeModel(GraphNodeType.COMMIT, (GraphKey.REPO_ID, GraphKey.COMMIT_SHA))
EVIDENCE = NodeModel(GraphNodeType.EVIDENCE, (GraphKey.EVIDENCE_ID,))

RECORDED_BY = EdgeModel(
    RelationshipType.RECORDED_BY, SNAPSHOT, EXTRACTION_RUN, (GraphKey.SNAPSHOT_ID,)
)
HAS_SNAPSHOT = EdgeModel(RelationshipType.HAS_SNAPSHOT, PROJECT, SNAPSHOT, (GraphKey.SNAPSHOT_ID,))
SELECTS_SNAPSHOT = EdgeModel(
    RelationshipType.SELECTS_SNAPSHOT, STAGE, SNAPSHOT, (GraphKey.SNAPSHOT_ID,)
)
HAS_STAGE = EdgeModel(RelationshipType.HAS_STAGE, PROJECT, STAGE)
HAS_COMPONENT = EdgeModel(
    RelationshipType.HAS_COMPONENT, SNAPSHOT, COMPONENT_STATE, (GraphKey.SNAPSHOT_ID,)
)
OF_COMPONENT = EdgeModel(
    RelationshipType.OF_COMPONENT, COMPONENT_STATE, COMPONENT, (GraphKey.SNAPSHOT_ID,)
)
COMPONENT_AT_COMMIT = EdgeModel(
    RelationshipType.AT_COMMIT, COMPONENT_STATE, COMMIT, (GraphKey.SNAPSHOT_ID,)
)
HAS_CODE_GRAPH = EdgeModel(
    RelationshipType.HAS_CODE_GRAPH, COMPONENT_STATE, CODE_GRAPH, (GraphKey.SNAPSHOT_ID,)
)
HAS_FILE = EdgeModel(RelationshipType.HAS_FILE, CODE_GRAPH, FILE, (GraphKey.SNAPSHOT_ID,))
FILE_AT_COMMIT = EdgeModel(RelationshipType.AT_COMMIT, FILE, COMMIT, (GraphKey.SNAPSHOT_ID,))
SNAPSHOT_HAS_EVIDENCE = EdgeModel(
    RelationshipType.HAS_EVIDENCE, SNAPSHOT, EVIDENCE, (GraphKey.SNAPSHOT_ID,)
)
FILE_HAS_EVIDENCE = EdgeModel(
    RelationshipType.HAS_EVIDENCE, FILE, EVIDENCE, (GraphKey.SNAPSHOT_ID,)
)
COMPONENT_HAS_EVIDENCE = EdgeModel(
    RelationshipType.HAS_EVIDENCE, COMPONENT_STATE, EVIDENCE, (GraphKey.SNAPSHOT_ID,)
)
EVIDENCES_OBSERVATION = EdgeModel(
    RelationshipType.EVIDENCES, EVIDENCE, OBSERVATION, (GraphKey.SNAPSHOT_ID,)
)

_OBSERVATION_CONSTRAINT = UniqueConstraint(
    "observation_identity", OBSERVATION.label, OBSERVATION.key_fields
)
_CONTEXT_CONSTRAINTS: tuple[UniqueConstraint, ...] = (
    UniqueConstraint("project_identity", PROJECT.label, PROJECT.key_fields),
    UniqueConstraint("stage_identity", STAGE.label, STAGE.key_fields),
    UniqueConstraint("snapshot_identity", SNAPSHOT.label, SNAPSHOT.key_fields),
    UniqueConstraint("extraction_run_identity", EXTRACTION_RUN.label, EXTRACTION_RUN.key_fields),
    UniqueConstraint("component_identity", COMPONENT.label, COMPONENT.key_fields),
    UniqueConstraint("component_state_identity", COMPONENT_STATE.label, COMPONENT_STATE.key_fields),
    UniqueConstraint("code_graph_identity", CODE_GRAPH.label, CODE_GRAPH.key_fields),
    UniqueConstraint("file_identity", FILE.label, FILE.key_fields),
    UniqueConstraint("commit_identity", COMMIT.label, COMMIT.key_fields),
    UniqueConstraint("evidence_identity", EVIDENCE.label, EVIDENCE.key_fields),
)


class Neo4jPersistenceWriter:
    def __init__(self, driver: Driver) -> None:
        self.driver = driver
        self._store = Neo4jGraphStore(driver)

    def persist_handoff(
        self,
        handoff: RelationshipHandoffResult,
        *,
        context: GraphContext | None = None,
    ) -> None:
        """Atomically replace the observation and context subgraph for this snapshot."""
        grouped = _group_entities(handoff)
        relationships = _prepare_relationships(handoff)
        resolved_context = _resolve_context(handoff, context)

        self._store.ensure_constraints((_OBSERVATION_CONSTRAINT, *_CONTEXT_CONSTRAINTS))
        self._store.ensure_relationship_record_constraints(
            row["relationship_type"] for row in relationships
        )

        context_payload = _prepare_context_payload(resolved_context)
        with self.driver.session(database="neo4j") as session:
            session.execute_write(
                self._replace_snapshot,
                handoff.snapshot_id,
                grouped,
                relationships,
                context_payload,
            )

    def persist_context(self, context: GraphContext) -> None:
        """Idempotently write or associate extended context without deleting existing code facts."""
        self._store.ensure_constraints(_CONTEXT_CONSTRAINTS)
        context_payload = _prepare_context_payload(context)
        with self.driver.session(database="neo4j") as session:
            session.execute_write(self._merge_context_tx, context_payload)

    def associate_persisted_snapshot(
        self,
        snapshot_id: str,
        *,
        project_id: str | None = None,
        project_name: str | None = None,
        project_source: str | None = None,
        project_public_url: str | None = None,
        stage_id: str | None = None,
        ordinal: int | None = None,
        snapshot_identity: SnapshotIdentity | None = None,
        sources: Sequence[Mapping[str, Any] | SourceFile] = (),
        run_id: str | None = None,
        origin_overrides: Mapping[str, str] | None = None,
        migration_role_overrides: Mapping[str, str] | None = None,
    ) -> GraphContext:
        """Associate persisted Neo4j facts with extended project/component/snapshot context."""
        entities = self.load_entities(snapshot_id)
        relationships = self.load_relationships(snapshot_id)
        existing = self._read_existing_context_hints(snapshot_id)
        if not entities and not existing["has_snapshot"]:
            raise ValueError(f"Snapshot {snapshot_id} has no persisted observations in Neo4j")

        context = build_graph_context(
            snapshot_id=snapshot_id,
            entities=entities,
            relationships=relationships,
            run_id=run_id or f"reconciled:{snapshot_id}",
            snapshot_identity=snapshot_identity or existing["snapshot_identity"],
            sources=sources,
            project_id=project_id or existing["project_id"],
            project_name=project_name or existing["project_name"],
            project_source=project_source or existing["project_source"],
            project_public_url=project_public_url or existing["project_public_url"],
            stage_id=stage_id or existing["stage_id"],
            ordinal=ordinal if ordinal is not None else existing["ordinal"],
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
            has_run_metadata=False,
        )
        self.persist_context(context)
        return context

    def load_snapshot_context(self, snapshot_id: str) -> dict[str, Any]:
        """Read persisted project, stage, snapshot, component, file, and evidence context."""
        return self._store.read_snapshot_context(snapshot_id)

    def load_entities(self, snapshot_id: str) -> dict[str, EntityFact]:
        """Read one snapshot into the same fact dictionary shape as all_entities."""
        entities: dict[str, EntityFact] = {}
        for properties in self._store.find_nodes(
            OBSERVATION, where={GraphKey.SNAPSHOT_ID: snapshot_id}, order_by=GraphKey.RECORD_ID
        ):
            values = {
                key: value
                for key, value in properties.items()
                if not key.startswith(GraphKey.SPAN_PREFIX)
            }
            if values[GraphKey.RECORD_TYPE] == "SymbolObservation":
                values["source_span"] = {
                    key.removeprefix(GraphKey.SPAN_PREFIX): value
                    for key, value in properties.items()
                    if key.startswith(GraphKey.SPAN_PREFIX)
                }
            fact = _FACT_TYPES[values[GraphKey.RECORD_TYPE]].model_validate(values)
            entities[fact.record_id] = fact
        return entities

    def load_relationships(self, snapshot_id: str) -> dict[str, RelationshipFact]:
        """Reconstruct one snapshot's relationship facts from edges and their endpoints."""
        relationships: dict[str, RelationshipFact] = {}
        for record in self._store.find_edges(
            endpoint_label=OBSERVATION.label, snapshot_id=snapshot_id, order_by=GraphKey.RECORD_ID
        ):
            properties = record["properties"]
            values = {
                key: value
                for key, value in properties.items()
                if not key.startswith(GraphKey.SPAN_PREFIX) and key != GraphKey.ORIGINAL_EDGE_JSON
            }
            values.update(
                relationship_type=record["relationship_type"],
                source_observation_id=record["source_id"],
                target_observation_id=record["target_id"],
            )
            span = {
                key.removeprefix(GraphKey.SPAN_PREFIX): value
                for key, value in properties.items()
                if key.startswith(GraphKey.SPAN_PREFIX)
            }
            if span:
                values["source_span"] = span
            if GraphKey.ORIGINAL_EDGE_JSON in properties:
                values["original_edge"] = json.loads(properties[GraphKey.ORIGINAL_EDGE_JSON])
            fact = RelationshipFact.model_validate(values)
            relationships[fact.record_id] = fact
        return relationships

    @staticmethod
    def _replace_snapshot(
        tx: ManagedTransaction,
        snapshot_id: str,
        grouped: dict[LiteralString, list[dict[str, Any]]],
        relationships: list[dict[str, Any]],
        context_payload: dict[str, Any],
    ) -> None:
        Neo4jGraphStore.delete_snapshot_context(tx, snapshot_id)
        Neo4jGraphStore.delete_snapshot_observations(tx, snapshot_id)
        for label, entities in grouped.items():
            Neo4jGraphStore.create_labeled_nodes(tx, OBSERVATION.label, label, entities)
        Neo4jGraphStore.create_dynamic_relationships(
            tx, OBSERVATION.label, snapshot_id, relationships
        )
        Neo4jPersistenceWriter._merge_context_tx(tx, context_payload)

    @staticmethod
    def _merge_context_tx(tx: ManagedTransaction, payload: dict[str, Any]) -> None:
        snapshot_id: str = payload[GraphKey.SNAPSHOT_ID]
        _merge_snapshot_and_run(tx, snapshot_id, payload[GraphKey.RUN_ID], payload)
        _merge_project_and_stage(tx, snapshot_id, payload["project"], payload["stage"])
        _merge_components(tx, snapshot_id, payload["components"])
        _merge_code_graphs(tx, snapshot_id, payload["code_graphs"])
        _merge_files(tx, snapshot_id, payload["files"])
        Neo4jGraphStore.link_snapshot_observations(tx, snapshot_id)
        _merge_evidences(tx, snapshot_id, payload["evidences"])

    def _read_existing_context_hints(self, snapshot_id: str) -> dict[str, Any]:
        row = self._store.read_snapshot_context_hints(snapshot_id) or {}
        snap = row.get("snapshot") if isinstance(row, Mapping) else None
        proj = row.get("project") if isinstance(row, Mapping) else None
        stage = row.get("stage") if isinstance(row, Mapping) else None

        snapshot_identity: SnapshotIdentity | None = None
        if isinstance(snap, Mapping) and snap.get(GraphKey.SNAPSHOT_IDENTITY_JSON):
            snapshot_identity = SnapshotIdentity.model_validate_json(
                str(snap[GraphKey.SNAPSHOT_IDENTITY_JSON])
            )
        return {
            "has_snapshot": snap is not None,
            "snapshot_identity": snapshot_identity,
            "project_id": proj.get(GraphKey.PROJECT_ID) if isinstance(proj, Mapping) else None,
            "project_name": proj.get(GraphKey.NAME) if isinstance(proj, Mapping) else None,
            "project_source": proj.get(GraphKey.SOURCE) if isinstance(proj, Mapping) else None,
            "project_public_url": (
                proj.get(GraphKey.PUBLIC_URL) if isinstance(proj, Mapping) else None
            ),
            "stage_id": stage.get(GraphKey.STAGE_ID) if isinstance(stage, Mapping) else None,
            "ordinal": stage.get(GraphKey.ORDINAL) if isinstance(stage, Mapping) else None,
        }


def _merge_snapshot_and_run(
    tx: ManagedTransaction, snapshot_id: str, run_id: str, payload: Mapping[str, Any]
) -> None:
    store = Neo4jGraphStore
    store.merge_node(
        tx,
        SNAPSHOT,
        key_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        props=payload["snapshot_props"],
        replace_props=True,
    )
    placeholder_run_id = f"snapshot-run:{snapshot_id}"
    if run_id != placeholder_run_id:
        store.cleanup_placeholder_run(tx, snapshot_id, placeholder_run_id)
    store.merge_node(
        tx,
        EXTRACTION_RUN,
        key_values={GraphKey.RUN_ID: run_id},
        props=payload["run_props"],
        replace_props=True,
    )
    store.merge_edge(
        tx,
        RECORDED_BY,
        source_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        target_values={GraphKey.RUN_ID: run_id},
        edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        props={GraphKey.RUN_ID: run_id},
    )


def _merge_project_and_stage(
    tx: ManagedTransaction,
    snapshot_id: str,
    project: Mapping[str, Any] | None,
    stage: Mapping[str, Any] | None,
) -> None:
    store = Neo4jGraphStore
    if project is not None:
        store.merge_node(
            tx,
            PROJECT,
            key_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
            props=project["props"],
            replace_props=False,
        )
        store.merge_edge(
            tx,
            HAS_SNAPSHOT,
            source_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
            target_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            props={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
        )
    if stage is not None:
        store.merge_node(
            tx,
            STAGE,
            key_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            props=stage["props"],
            replace_props=False,
        )
        store.merge_edge(
            tx,
            SELECTS_SNAPSHOT,
            source_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            target_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            props=stage["edge_props"],
        )
        if project is not None:
            store.merge_edge(
                tx,
                HAS_STAGE,
                source_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
                target_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            )


def _merge_components(
    tx: ManagedTransaction, snapshot_id: str, components: Sequence[Mapping[str, Any]]
) -> None:
    if not components:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(tx, COMPONENT, components, props_field="component_props", replace_props=False)
    store.merge_nodes(
        tx, COMPONENT_STATE, components, fixed_keys=snap_scope, props_field="state_props"
    )
    store.merge_edges(
        tx,
        HAS_COMPONENT,
        components,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    store.merge_edges(
        tx,
        OF_COMPONENT,
        components,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    commits = [row for row in components if row[GraphKey.COMMIT_SHA] is not None]
    if commits:
        store.merge_nodes(tx, COMMIT, commits, props_field="commit_props", replace_props=False)
        store.merge_edges(
            tx,
            COMPONENT_AT_COMMIT,
            commits,
            fixed_source=snap_scope,
            fixed_edge=snap_scope,
            props_from_row={
                GraphKey.REPO_ID: GraphKey.REPO_ID,
                GraphKey.COMMIT_SHA: GraphKey.COMMIT_SHA,
            },
        )


def _merge_code_graphs(
    tx: ManagedTransaction, snapshot_id: str, code_graphs: Sequence[Mapping[str, Any]]
) -> None:
    if not code_graphs:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(tx, CODE_GRAPH, code_graphs, fixed_keys=snap_scope)
    store.merge_edges(
        tx,
        HAS_CODE_GRAPH,
        code_graphs,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    store.link_code_graph_members(
        tx, snapshot_id, [row for row in code_graphs if row["member_observation_ids"]]
    )


def _merge_files(
    tx: ManagedTransaction, snapshot_id: str, files: Sequence[Mapping[str, Any]]
) -> None:
    if not files:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(tx, FILE, files, fixed_keys=snap_scope)
    store.merge_edges(
        tx,
        HAS_FILE,
        files,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.FILE_ID: GraphKey.FILE_ID},
    )
    file_commits = [
        {
            GraphKey.REPO_ID: row[GraphKey.REPO_ID],
            GraphKey.COMMIT_SHA: row[GraphKey.COMMIT_SHA],
            GraphKey.FILE_ID: row[GraphKey.FILE_ID],
            "props": {
                GraphKey.REPO_ID: row[GraphKey.REPO_ID],
                GraphKey.COMMIT_SHA: row[GraphKey.COMMIT_SHA],
            },
        }
        for row in files
        if row[GraphKey.COMMIT_SHA] is not None
    ]
    if file_commits:
        store.merge_nodes(tx, COMMIT, file_commits, replace_props=False)
        store.merge_edges(
            tx,
            FILE_AT_COMMIT,
            file_commits,
            fixed_source=snap_scope,
            fixed_edge=snap_scope,
            props_from_row={GraphKey.COMMIT_SHA: GraphKey.COMMIT_SHA},
        )
    store.link_file_declarations(tx, snapshot_id)


def _merge_evidences(
    tx: ManagedTransaction, snapshot_id: str, evidences: Sequence[Mapping[str, Any]]
) -> None:
    if not evidences:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    ev_prop = {GraphKey.EVIDENCE_ID: GraphKey.EVIDENCE_ID}
    store.merge_nodes(tx, EVIDENCE, evidences, replace_props=False)
    store.merge_edges(
        tx,
        SNAPSHOT_HAS_EVIDENCE,
        evidences,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    obs_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.OBSERVATION_ID: obs_id}
        for row in evidences
        for obs_id in row["observation_ids"]
    ]
    store.merge_edges(
        tx,
        EVIDENCES_OBSERVATION,
        obs_links,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    file_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.FILE_ID: file_id}
        for row in evidences
        for file_id in row["file_ids"]
    ]
    store.merge_edges(
        tx,
        FILE_HAS_EVIDENCE,
        file_links,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    comp_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.REPO_ID: repo_id}
        for row in evidences
        for repo_id in row["component_repo_ids"]
    ]
    store.merge_edges(
        tx,
        COMPONENT_HAS_EVIDENCE,
        comp_links,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    rel_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.RECORD_ID: rel_id}
        for row in evidences
        for rel_id in row["relationship_record_ids"]
    ]
    store.link_relationship_evidence(tx, snapshot_id, rel_links)


def _group_entities(
    handoff: RelationshipHandoffResult,
) -> dict[LiteralString, list[dict[str, Any]]]:
    grouped: dict[LiteralString, list[dict[str, Any]]] = {label: [] for label in _FACT_TYPES}
    for fact in handoff.all_entities.values():
        if fact.snapshot_id != handoff.snapshot_id:
            raise ValueError(f"Entity {fact.record_id} is outside snapshot {handoff.snapshot_id}")
        properties = fact.model_dump(exclude={"source_span"}, exclude_none=True)
        if isinstance(fact, SymbolObservationFact):
            properties.update(
                {
                    f"{GraphKey.SPAN_PREFIX}{key}": value
                    for key, value in fact.source_span.model_dump(exclude_none=True).items()
                }
            )
        grouped[fact.record_type].append(properties)
    return grouped


def _prepare_relationships(handoff: RelationshipHandoffResult) -> list[dict[str, Any]]:
    relationships: list[dict[str, Any]] = []
    for fact in handoff.all_relationships.values():
        if fact.snapshot_id != handoff.snapshot_id:
            raise ValueError(
                f"Relationship {fact.record_id} is outside snapshot {handoff.snapshot_id}"
            )
        properties = fact.model_dump(
            exclude={
                "record_type",
                "relationship_type",
                "source_observation_id",
                "target_observation_id",
                "source_span",
                "original_edge",
            },
            exclude_none=True,
        )
        if fact.source_span is not None:
            properties.update(
                {
                    f"{GraphKey.SPAN_PREFIX}{key}": value
                    for key, value in fact.source_span.model_dump(exclude_none=True).items()
                }
            )
        if fact.original_edge is not None:
            properties[GraphKey.ORIGINAL_EDGE_JSON] = json.dumps(
                fact.original_edge, ensure_ascii=False
            )
        relationships.append(
            {
                "relationship_type": str(fact.relationship_type),
                "source_observation_id": fact.source_observation_id,
                "target_observation_id": fact.target_observation_id,
                "properties": properties,
            }
        )
    return relationships


def _resolve_context(
    handoff: RelationshipHandoffResult, context: GraphContext | None
) -> GraphContext:
    if context is None:
        return build_graph_context(
            snapshot_id=handoff.snapshot_id,
            entities=handoff.all_entities,
            relationships=handoff.all_relationships,
            handoff_issue_count=len(handoff.issues),
            has_run_metadata=False,
        )
    if context.snapshot_id != handoff.snapshot_id:
        raise ValueError(
            f"GraphContext snapshot {context.snapshot_id} does not match "
            f"handoff snapshot {handoff.snapshot_id}"
        )
    return context


def _compact(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in mapping.items() if value is not None}


def _prepare_context_payload(context: GraphContext) -> dict[str, Any]:
    """Flatten GraphContext into Neo4j-primitive property maps."""
    cov = context.coverage
    snapshot_props = _compact(
        {
            GraphKey.SNAPSHOT_ID: context.snapshot_id,
            GraphKey.ANALYSIS_ID: context.analysis_id,
            GraphKey.SCHEMA_VERSION: context.schema_version,
            GraphKey.COVERAGE_STATUS: cov.status,
            GraphKey.MISSING_CONTEXT: list(context.missing_context),
            GraphKey.PROJECT_ID: context.project.project_id if context.project else None,
            GraphKey.STAGE_ID: context.stage.stage_id if context.stage else None,
        }
    )
    if (ident := context.snapshot_identity) is not None:
        snapshot_props.update(
            {
                GraphKey.SOURCE_SNAPSHOT_ID: ident.source_snapshot_id,
                GraphKey.EXTRACTOR_SET_DIGEST: ident.extractor_set_digest,
                GraphKey.EXTRACTION_CONFIG_DIGEST: ident.extraction_config_digest,
                GraphKey.EXTRACTION_CONFIG_JSON: json.dumps(
                    ident.extraction_config, ensure_ascii=False
                ),
                GraphKey.EXTRACTORS_JSON: json.dumps(
                    [ext.model_dump(by_alias=True) for ext in ident.extractors],
                    ensure_ascii=False,
                ),
                GraphKey.SNAPSHOT_IDENTITY_JSON: ident.model_dump_json(by_alias=True),
            }
        )

    run_status = (
        "reconciled"
        if "extraction_run_metadata" in context.missing_context
        else ("completed" if cov.status == "complete" else "partial")
    )
    run_props = _compact(
        {
            GraphKey.RUN_ID: context.run_id,
            GraphKey.SNAPSHOT_ID: context.snapshot_id,
            GraphKey.STATUS: run_status,
            GraphKey.COVERAGE_STATUS: cov.status,
            GraphKey.SELECTED_FILE_COUNT: cov.selected_file_count,
            GraphKey.COVERED_FILE_COUNT: cov.covered_file_count,
            GraphKey.UNCOVERED_FILE_COUNT: cov.uncovered_file_count,
            GraphKey.SKIPPED_FILE_COUNT: cov.skipped_file_count,
            GraphKey.ENTITY_COUNT: cov.entity_count,
            GraphKey.SYMBOL_COUNT: cov.symbol_count,
            GraphKey.EXTERNAL_SYMBOL_COUNT: cov.external_symbol_count,
            GraphKey.UNRESOLVED_SYMBOL_COUNT: cov.unresolved_symbol_count,
            GraphKey.RELATIONSHIP_COUNT: cov.relationship_count,
            GraphKey.RELATIONSHIP_ISSUE_COUNT: cov.relationship_issue_count,
            GraphKey.HANDOFF_ISSUE_COUNT: cov.handoff_issue_count,
            GraphKey.MISSING_CONTEXT: list(context.missing_context),
            GraphKey.LOADED_BY_LANGUAGE_JSON: (
                json.dumps(cov.loaded_by_language, ensure_ascii=False)
                if cov.loaded_by_language
                else None
            ),
            GraphKey.SKIPPED_BY_REASON_JSON: (
                json.dumps(cov.skipped_by_reason, ensure_ascii=False)
                if cov.skipped_by_reason
                else None
            ),
            GraphKey.FAILED_SOURCES_JSON: (
                json.dumps(cov.failed_sources, ensure_ascii=False) if cov.failed_sources else None
            ),
            GraphKey.UNCOVERED_FILES_JSON: (
                json.dumps(cov.uncovered_files, ensure_ascii=False) if cov.uncovered_files else None
            ),
        }
    )

    project_row = None
    if context.project is not None:
        project_row = {
            GraphKey.PROJECT_ID: context.project.project_id,
            "props": _compact(
                {
                    GraphKey.PROJECT_ID: context.project.project_id,
                    GraphKey.NAME: context.project.name,
                    GraphKey.SOURCE: context.project.source,
                    GraphKey.PUBLIC_URL: context.project.public_url,
                }
            ),
        }

    stage_row = None
    if (st := context.stage) is not None:
        stage_row = {
            GraphKey.STAGE_KEY: st.stage_key,
            "props": _compact(
                {
                    GraphKey.STAGE_KEY: st.stage_key,
                    GraphKey.STAGE_ID: st.stage_id,
                    GraphKey.STEP_ID: st.step_id,
                    GraphKey.PROJECT_ID: st.project_id,
                    GraphKey.ORDINAL: st.ordinal,
                }
            ),
            "edge_props": _compact(
                {
                    GraphKey.STAGE_ID: st.stage_id,
                    GraphKey.STEP_ID: st.step_id,
                    GraphKey.ORDINAL: st.ordinal,
                    GraphKey.UMBRELLA_REF: st.umbrella_ref,
                    GraphKey.UMBRELLA_COMMIT_SHA: st.umbrella_commit_sha,
                }
            ),
        }

    components = [
        {
            GraphKey.REPO_ID: comp.repo_id,
            GraphKey.COMMIT_SHA: comp.commit_sha,
            "component_props": _compact(
                {
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.KEY: comp.repo_id,
                    GraphKey.NAME: comp.repo_id,
                    GraphKey.PUBLIC_URL: comp.public_url,
                    GraphKey.PROJECT_ID: context.project.project_id if context.project else None,
                }
            ),
            "state_props": _compact(
                {
                    GraphKey.COMPONENT_STATE_ID: f"{context.snapshot_id}:{comp.repo_id}",
                    GraphKey.SNAPSHOT_ID: context.snapshot_id,
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.COMMIT_SHA: comp.commit_sha,
                    GraphKey.REF: comp.ref,
                    GraphKey.ORIGIN: comp.origin,
                    GraphKey.MIGRATION_ROLE: comp.migration_role,
                    GraphKey.PUBLIC_URL: comp.public_url,
                    GraphKey.SELECTED_FILE_COUNT: comp.selected_file_count,
                    GraphKey.COVERED_FILE_COUNT: comp.covered_file_count,
                    GraphKey.UNCOVERED_FILE_COUNT: comp.uncovered_file_count,
                    GraphKey.SYMBOL_COUNT: comp.symbol_count,
                    GraphKey.UNRESOLVED_SYMBOL_COUNT: comp.unresolved_symbol_count,
                    GraphKey.COVERAGE_STATUS: comp.coverage_status,
                    GraphKey.MISSING_CONTEXT: list(comp.missing_context),
                }
            ),
            "commit_props": _compact(
                {
                    GraphKey.COMMIT_ID: (
                        f"{comp.repo_id}@{comp.commit_sha}" if comp.commit_sha else None
                    ),
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.COMMIT_SHA: comp.commit_sha,
                    GraphKey.REF: comp.ref,
                    GraphKey.PUBLIC_URL: (
                        f"{comp.public_url}/commit/{comp.commit_sha}"
                        if comp.public_url and comp.commit_sha
                        else None
                    ),
                }
            ),
        }
        for comp in context.components
    ]

    code_graphs = [
        {
            GraphKey.REPO_ID: cg.repo_id,
            "member_observation_ids": list(cg.member_observation_ids),
            "props": _compact(
                {
                    GraphKey.RECORD_ID: cg.record_id,
                    GraphKey.SNAPSHOT_ID: context.snapshot_id,
                    GraphKey.REPO_ID: cg.repo_id,
                    GraphKey.COMMIT_SHA: cg.commit_sha,
                    GraphKey.EXTRACTOR_NAME: cg.extractor.name,
                    GraphKey.EXTRACTOR_VERSION: cg.extractor.version,
                    GraphKey.MEMBER_OBSERVATION_COUNT: len(cg.member_observation_ids),
                    GraphKey.FILE_OBSERVATION_COUNT: len(cg.file_observation_ids),
                }
            ),
        }
        for cg in context.code_graphs
    ]

    files = []
    for f_ctx in context.files:
        f_props = _compact(
            {
                GraphKey.FILE_ID: f_ctx.file_id,
                GraphKey.SNAPSHOT_ID: context.snapshot_id,
                GraphKey.REPO_ID: f_ctx.repo_id,
                GraphKey.PATH: f_ctx.path,
                GraphKey.NAME: f_ctx.name,
                GraphKey.COMMIT_SHA: f_ctx.commit_sha,
                GraphKey.LANGUAGE: f_ctx.language,
                GraphKey.SIZE_BYTES: f_ctx.size_bytes,
                GraphKey.CONTENT_SHA256: f_ctx.content_sha256,
                GraphKey.PUBLIC_URL: f_ctx.public_url,
                GraphKey.GITHUB_URL: f_ctx.github_url,
                GraphKey.EXTRACTION_STATUS: f_ctx.extraction_status,
                GraphKey.SYMBOL_COUNT: f_ctx.symbol_count,
            }
        )
        if f_ctx.source_span is not None:
            f_props.update(
                {
                    f"{GraphKey.SPAN_PREFIX}{key}": value
                    for key, value in f_ctx.source_span.model_dump(exclude_none=True).items()
                }
            )
        files.append(
            {
                GraphKey.FILE_ID: f_ctx.file_id,
                GraphKey.REPO_ID: f_ctx.repo_id,
                GraphKey.COMMIT_SHA: f_ctx.commit_sha,
                "props": f_props,
            }
        )

    evidences = [
        {
            GraphKey.EVIDENCE_ID: ev.evidence_id,
            "observation_ids": list(ev.observation_ids),
            "file_ids": list(ev.file_ids),
            "component_repo_ids": list(ev.component_repo_ids),
            "relationship_record_ids": list(ev.relationship_record_ids),
            "props": _compact(
                {
                    GraphKey.EVIDENCE_ID: ev.evidence_id,
                    GraphKey.KIND: ev.kind,
                    GraphKey.LOCATOR: ev.locator,
                    GraphKey.REPO_ID: ev.repo_id,
                    GraphKey.COMMIT_SHA: ev.commit_sha,
                    GraphKey.PATH: ev.path,
                    GraphKey.START_LINE: ev.start_line,
                    GraphKey.END_LINE: ev.end_line,
                    GraphKey.START_COLUMN: ev.start_column,
                    GraphKey.END_COLUMN: ev.end_column,
                    GraphKey.GITHUB_URL: ev.github_url,
                }
            ),
        }
        for ev in context.evidences
    ]

    return {
        GraphKey.SNAPSHOT_ID: context.snapshot_id,
        GraphKey.RUN_ID: context.run_id,
        "snapshot_props": snapshot_props,
        "run_props": run_props,
        "project": project_row,
        "stage": stage_row,
        "components": components,
        "code_graphs": code_graphs,
        "files": files,
        "evidences": evidences,
    }
