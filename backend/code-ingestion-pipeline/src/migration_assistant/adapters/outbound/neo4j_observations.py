"""Persist and load snapshot observation nodes and symbol-to-symbol relationships."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, LiteralString, cast

from neo4j import ManagedTransaction

from migration_assistant.adapters.outbound.neo4j_models import OBSERVATION
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipFact,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)

type EntityFact = (
    SymbolObservationFact | ExternalSymbolObservationFact | UnresolvedSymbolObservationFact
)

FACT_TYPES: dict[LiteralString, type[EntityFact]] = {
    "SymbolObservation": SymbolObservationFact,
    "ExternalSymbolObservation": ExternalSymbolObservationFact,
    "UnresolvedSymbolObservation": UnresolvedSymbolObservationFact,
}


def group_entities(
    handoff: RelationshipHandoffResult,
) -> dict[LiteralString, list[dict[str, Any]]]:
    """Validate snapshot boundaries and group entity facts by concrete Neo4j label."""
    grouped: dict[LiteralString, list[dict[str, Any]]] = {label: [] for label in FACT_TYPES}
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


def prepare_relationships(handoff: RelationshipHandoffResult) -> list[dict[str, Any]]:
    """Validate and flatten symbol-to-symbol relationships for dynamic Neo4j insertion."""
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


def delete_snapshot_observations(tx: ManagedTransaction, snapshot_id: str) -> None:
    """Delete all observation-to-observation edges and Observation nodes in a snapshot."""
    snap_k = GraphKey.SNAPSHOT_ID
    obs_lbl = OBSERVATION.label
    tx.run(
        cast(
            LiteralString,
            f"MATCH (:{obs_lbl} {{{snap_k}: $snapshot_id}})-[r]->"
            f"(:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            f"WHERE r.{snap_k} = $snapshot_id DELETE r",
        ),
        snapshot_id=snapshot_id,
    ).consume()
    Neo4jGraphStore.delete_nodes(tx, OBSERVATION, where={snap_k: snapshot_id})


def create_dynamic_relationships(
    tx: ManagedTransaction, snapshot_id: str, relationships: Sequence[Mapping[str, Any]]
) -> None:
    """Verify endpoints and create symbol-to-symbol edges with dynamic relationship types."""
    if not relationships:
        return
    label = OBSERVATION.label
    snap_k = GraphKey.SNAPSHOT_ID
    obs_k = GraphKey.OBSERVATION_ID
    rec_k = GraphKey.RECORD_ID
    missing = tx.run(
        cast(
            LiteralString,
            "UNWIND $relationships AS relationship "
            f"OPTIONAL MATCH (source:{label} {{{snap_k}: $snapshot_id, "
            f"{obs_k}: relationship.source_observation_id}}) "
            f"OPTIONAL MATCH (target:{label} {{{snap_k}: $snapshot_id, "
            f"{obs_k}: relationship.target_observation_id}}) "
            "WITH relationship, source, target WHERE source IS NULL OR target IS NULL "
            f"RETURN relationship.properties.{rec_k} AS record_id, "
            "relationship.source_observation_id AS source_id, "
            "relationship.target_observation_id AS target_id, "
            "source IS NULL AS source_missing LIMIT 1",
        ),
        snapshot_id=snapshot_id,
        relationships=list(relationships),
    ).single()
    if missing is not None:
        role = "source" if missing["source_missing"] else "target"
        raise ValueError(
            f"Relationship {missing['record_id']} missing {role} observation "
            f"{missing[f'{role}_id']} in snapshot {snapshot_id}"
        )
    tx.run(
        cast(
            LiteralString,
            "UNWIND $relationships AS relationship "
            f"MATCH (source:{label} {{{snap_k}: $snapshot_id, "
            f"{obs_k}: relationship.source_observation_id}}), "
            f"(target:{label} {{{snap_k}: $snapshot_id, "
            f"{obs_k}: relationship.target_observation_id}}) "
            "CREATE (source)-[r:$(relationship.relationship_type)]->(target) "
            "SET r = relationship.properties",
        ),
        snapshot_id=snapshot_id,
        relationships=list(relationships),
    ).consume()


def write_snapshot_observations(
    tx: ManagedTransaction,
    snapshot_id: str,
    grouped: Mapping[LiteralString, list[dict[str, Any]]],
    relationships: Sequence[Mapping[str, Any]],
) -> None:
    """Create all Observation nodes and symbol relationships inside an active transaction."""
    for label, entities in grouped.items():
        Neo4jGraphStore.create_labeled_nodes(tx, OBSERVATION.label, label, entities)
    create_dynamic_relationships(tx, snapshot_id, relationships)


def load_entities(store: Neo4jGraphStore, snapshot_id: str) -> dict[str, EntityFact]:
    """Read one snapshot into the same fact dictionary shape as all_entities."""
    entities: dict[str, EntityFact] = {}
    for properties in store.find_nodes(
        OBSERVATION, where={GraphKey.SNAPSHOT_ID: snapshot_id}, order_by=GraphKey.RECORD_ID
    ):
        fact = _read_entity(properties)
        entities[fact.record_id] = fact
    return entities


def _read_entity(properties: Mapping[str, Any]) -> EntityFact:
    values = {
        key: value for key, value in properties.items() if not key.startswith(GraphKey.SPAN_PREFIX)
    }
    if values[GraphKey.RECORD_TYPE] == "SymbolObservation":
        values["source_span"] = _read_span(properties)
    return FACT_TYPES[values[GraphKey.RECORD_TYPE]].model_validate(values)


def _read_span(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key.removeprefix(GraphKey.SPAN_PREFIX): value
        for key, value in properties.items()
        if key.startswith(GraphKey.SPAN_PREFIX)
    }


def find_observation_edges(store: Neo4jGraphStore, snapshot_id: str) -> list[dict[str, Any]]:
    """Query all symbol-to-symbol relationships belonging to one snapshot."""
    label = OBSERVATION.label
    snap_k = GraphKey.SNAPSHOT_ID
    obs_k = GraphKey.OBSERVATION_ID
    rec_k = GraphKey.RECORD_ID
    query = cast(
        LiteralString,
        f"MATCH (source:{label} {{{snap_k}: $snapshot_id}})-[r]->"
        f"(target:{label} {{{snap_k}: $snapshot_id}}) "
        f"WHERE r.{snap_k} = $snapshot_id "
        "RETURN properties(r) AS properties, type(r) AS relationship_type, "
        f"source.{obs_k} AS source_id, target.{obs_k} AS target_id "
        f"ORDER BY r.{rec_k}",
    )
    return [dict(row) for row in store.query_all(query, snapshot_id=snapshot_id)]


def load_relationships(store: Neo4jGraphStore, snapshot_id: str) -> dict[str, RelationshipFact]:
    """Reconstruct one snapshot's relationship facts from edges and their endpoints."""
    relationships: dict[str, RelationshipFact] = {}
    for record in find_observation_edges(store, snapshot_id):
        fact = _read_relationship(record)
        relationships[fact.record_id] = fact
    return relationships


def _read_relationship(record: Mapping[str, Any]) -> RelationshipFact:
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
    span = _read_span(properties)
    if span:
        values["source_span"] = span
    if GraphKey.ORIGINAL_EDGE_JSON in properties:
        values["original_edge"] = json.loads(properties[GraphKey.ORIGINAL_EDGE_JSON])
    return RelationshipFact.model_validate(values)


def load_observation_neighbors(
    store: Neo4jGraphStore, snapshot_id: str, observation_id: str
) -> RelationshipHandoffResult:
    """Load one observation and its incident edges within the requested snapshot."""
    label = OBSERVATION.label
    snap_k = GraphKey.SNAPSHOT_ID
    obs_k = GraphKey.OBSERVATION_ID
    query = cast(
        LiteralString,
        f"MATCH (selected:{label} {{{snap_k}: $snapshot_id, {obs_k}: $observation_id}}) "
        f"OPTIONAL MATCH (selected)-[r]-(neighbor:{label} {{{snap_k}: $snapshot_id}}) "
        f"WHERE r.{snap_k} = $snapshot_id "
        "RETURN properties(selected) AS selected, properties(neighbor) AS neighbor, "
        "properties(r) AS properties, type(r) AS relationship_type, "
        f"startNode(r).{obs_k} AS source_id, endNode(r).{obs_k} AS target_id",
    )
    records = store.query_all(
        query, routing_="r", snapshot_id=snapshot_id, observation_id=observation_id
    )
    entities: dict[str, EntityFact] = {}
    relationships: dict[str, RelationshipFact] = {}
    try:
        if records:
            selected = _read_entity(records[0]["selected"])
            entities[selected.record_id] = selected
        for record in records:
            if record["neighbor"] is not None:
                neighbor = _read_entity(record["neighbor"])
                entities[neighbor.record_id] = neighbor
                relationship = _read_relationship(record)
                relationships[relationship.record_id] = relationship
    except KeyError as exc:
        raise ValueError(f"Invalid observation or relationship record in Neo4j: {exc}") from exc
    return RelationshipHandoffResult(
        snapshot_id=snapshot_id,
        entity_count=len(entities),
        relationship_count=len(relationships),
        all_entities=entities,
        all_relationships=relationships,
    )
