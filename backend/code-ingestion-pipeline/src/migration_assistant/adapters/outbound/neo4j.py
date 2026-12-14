"""Persist observation and relationship facts and reconstruct them on read."""

import json
from hashlib import sha256
from typing import Any, LiteralString, cast

from neo4j import Driver, ManagedTransaction, Record

from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipFact,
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


def _read_properties(properties: dict[str, Any]) -> dict[str, Any]:
    values = {}
    source_span = {}
    for key, value in properties.items():
        if key.startswith("span_"):
            source_span[key.removeprefix("span_")] = value
        elif key == "original_edge_json":
            values["original_edge"] = json.loads(value)
        else:
            values[key] = value
    if source_span:
        values["source_span"] = source_span
    return values


def _read_entity(properties: dict[str, Any]) -> EntityFact:
    fact_type = _FACT_TYPES.get(properties.get("record_type"))
    if fact_type is None:
        raise ValueError("Unknown observation record type in Neo4j")
    return fact_type.model_validate(_read_properties(properties))


def _read_relationship(record: Record) -> RelationshipFact:
    values = _read_properties(record["properties"])
    return RelationshipFact(
        **values,
        relationship_type=record["relationship_type"],
        source_observation_id=record["source_id"],
        target_observation_id=record["target_id"],
    )


class Neo4jPersistenceWriter:
    def __init__(self, driver: Driver) -> None:
        self.driver = driver

    def persist_handoff(self, handoff: RelationshipHandoffResult) -> None:
        """Atomically replace the observation subgraph belonging to this snapshot."""
        grouped: dict[LiteralString, list[dict[str, Any]]] = {label: [] for label in _FACT_TYPES}
        for fact in handoff.all_entities.values():
            if fact.snapshot_id != handoff.snapshot_id:
                raise ValueError(
                    f"Entity {fact.record_id} is outside snapshot {handoff.snapshot_id}"
                )
            properties = fact.model_dump(exclude={"source_span"}, exclude_none=True)
            if isinstance(fact, SymbolObservationFact):
                properties.update(
                    {
                        f"span_{key}": value
                        for key, value in fact.source_span.model_dump(exclude_none=True).items()
                    }
                )
            grouped[fact.record_type].append(properties)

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
                        f"span_{key}": value
                        for key, value in fact.source_span.model_dump(exclude_none=True).items()
                    }
                )
            if fact.original_edge is not None:
                properties["original_edge_json"] = json.dumps(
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

        self.driver.execute_query(
            "CREATE CONSTRAINT observation_identity IF NOT EXISTS "
            "FOR (n:Observation) REQUIRE (n.snapshot_id, n.observation_id) IS UNIQUE",
            database_="neo4j",
        )
        for relationship_type in {row["relationship_type"] for row in relationships}:
            # Preserve literal backslashes through Cypher's Unicode-escape preprocessing.
            escaped_type = relationship_type.replace("\\", r"\u005C").replace("`", "``")
            # Constraint types require a quoted identifier; names and data remain parameters.
            query = cast(
                LiteralString,
                "CREATE CONSTRAINT $name IF NOT EXISTS "
                f"FOR ()-[r:`{escaped_type}`]-() REQUIRE r.record_id IS UNIQUE",
            )
            self.driver.execute_query(
                query,
                name=f"relationship_record_id_{sha256(relationship_type.encode()).hexdigest()}",
                database_="neo4j",
            )
        with self.driver.session(database="neo4j") as session:
            session.execute_write(
                self._replace_snapshot, handoff.snapshot_id, grouped, relationships
            )

    @staticmethod
    def _replace_snapshot(
        tx: ManagedTransaction,
        snapshot_id: str,
        grouped: dict[LiteralString, list[dict[str, Any]]],
        relationships: list[dict[str, Any]],
    ) -> None:
        tx.run(
            "MATCH (:Observation {snapshot_id: $snapshot_id})-[r]->"
            "(:Observation {snapshot_id: $snapshot_id}) "
            "WHERE r.snapshot_id = $snapshot_id DELETE r",
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            "MATCH (n:Observation {snapshot_id: $snapshot_id}) DELETE n",
            snapshot_id=snapshot_id,
        ).consume()
        for label, entities in grouped.items():
            if entities:
                tx.run(
                    f"UNWIND $entities AS entity CREATE (n:Observation:{label}) SET n = entity",
                    entities=entities,
                ).consume()

        if relationships:
            missing = tx.run(
                "UNWIND $relationships AS relationship "
                "OPTIONAL MATCH (source:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.source_observation_id}) "
                "OPTIONAL MATCH (target:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.target_observation_id}) "
                "WITH relationship, source, target WHERE source IS NULL OR target IS NULL "
                "RETURN relationship.properties.record_id AS record_id, "
                "relationship.source_observation_id AS source_id, "
                "relationship.target_observation_id AS target_id, "
                "source IS NULL AS source_missing LIMIT 1",
                snapshot_id=snapshot_id,
                relationships=relationships,
            ).single()
            if missing is not None:
                role = "source" if missing["source_missing"] else "target"
                raise ValueError(
                    f"Relationship {missing['record_id']} missing {role} observation "
                    f"{missing[f'{role}_id']} in snapshot {snapshot_id}"
                )
            tx.run(
                "UNWIND $relationships AS relationship "
                "MATCH (source:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.source_observation_id}), "
                "(target:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.target_observation_id}) "
                "CREATE (source)-[r:$(relationship.relationship_type)]->(target) "
                "SET r = relationship.properties",
                snapshot_id=snapshot_id,
                relationships=relationships,
            ).consume()

    def load_entities(self, snapshot_id: str) -> dict[str, EntityFact]:
        """Read one snapshot into the same fact dictionary shape as all_entities."""
        records, _, _ = self.driver.execute_query(
            "MATCH (n:Observation {snapshot_id: $snapshot_id}) "
            "RETURN properties(n) AS properties ORDER BY n.record_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        return {fact.record_id: fact for fact in (_read_entity(r["properties"]) for r in records)}

    def load_relationships(self, snapshot_id: str) -> dict[str, RelationshipFact]:
        """Reconstruct one snapshot's relationship facts from edges and their endpoints."""
        records, _, _ = self.driver.execute_query(
            "MATCH (source:Observation {snapshot_id: $snapshot_id})-[r]->"
            "(target:Observation {snapshot_id: $snapshot_id}) "
            "WHERE r.snapshot_id = $snapshot_id "
            "RETURN properties(r) AS properties, type(r) AS relationship_type, "
            "source.observation_id AS source_id, target.observation_id AS target_id "
            "ORDER BY r.record_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        return {fact.record_id: fact for fact in map(_read_relationship, records)}

    def load_observation_neighbors(
        self, snapshot_id: str, observation_id: str
    ) -> RelationshipHandoffResult:
        """Read the selected observation and its incident facts in one snapshot."""
        records, _, _ = self.driver.execute_query(
            "MATCH (selected:Observation {snapshot_id: $snapshot_id, "
            "observation_id: $observation_id}) "
            "OPTIONAL MATCH (selected)-[r]-(neighbor:Observation {snapshot_id: $snapshot_id}) "
            "WHERE r.snapshot_id = $snapshot_id "
            "RETURN properties(selected) AS selected, properties(neighbor) AS neighbor, "
            "properties(r) AS properties, type(r) AS relationship_type, "
            "startNode(r).observation_id AS source_id, endNode(r).observation_id AS target_id",
            snapshot_id=snapshot_id,
            observation_id=observation_id,
            routing_="r",
            database_="neo4j",
        )
        entities = {}
        relationships = {}
        if records:
            selected = _read_entity(records[0]["selected"])
            entities[selected.record_id] = selected
        for record in records:
            if record["neighbor"] is not None:
                neighbor = _read_entity(record["neighbor"])
                entities[neighbor.record_id] = neighbor
                relationship = _read_relationship(record)
                relationships[relationship.record_id] = relationship
        return RelationshipHandoffResult(
            snapshot_id=snapshot_id,
            entity_count=len(entities),
            relationship_count=len(relationships),
            all_entities=entities,
            all_relationships=relationships,
        )
