"""Build API summaries for observations and their direct relationships."""

from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipType,
    SymbolQuerySymbol,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.source_span import SourceSpan

from .symbol_query import SnapshotEntity

Direction = Literal["incoming", "outgoing"]

# Each pair gives the action of the source and how it relates to the target.
RELATIONSHIP_LABELS: dict[str, tuple[str, str]] = {
    RelationshipType.HAS_SNAPSHOT: ("Has snapshot", "Snapshot of"),
    RelationshipType.HAS_BASELINE: ("Has baseline", "Baseline for"),
    RelationshipType.HAS_COMPONENT: ("Has component", "Component of"),
    RelationshipType.OF_COMPONENT: ("Of component", "Has component state"),
    RelationshipType.HAS_CODE_GRAPH: ("Has code graph", "Code graph of"),
    RelationshipType.HAS_FILE: ("Has file", "File of"),
    RelationshipType.RECORDED_BY: ("Recorded by", "Records"),
    RelationshipType.SCOPES: ("Scopes", "Scoped by"),
    RelationshipType.CHANGED: ("Changed", "Changed by"),
    RelationshipType.SAME_ENTITY_AS: ("Same entity as", "Same entity as"),
    RelationshipType.PROVIDES: ("Provides", "Provided by"),
    RelationshipType.USES: ("Uses", "Used by"),
    RelationshipType.HOSTS: ("Hosts", "Hosted by"),
    RelationshipType.STORES: ("Stores", "Stored by"),
    RelationshipType.PUBLISHES: ("Publishes", "Published by"),
    RelationshipType.SUBSCRIBES: ("Subscribes to", "Subscribed to by"),
    RelationshipType.CHILD_OF: ("Child of", "Parent of"),
    RelationshipType.HAS_CHUNK: ("Has chunk", "Chunk of"),
    RelationshipType.EMBEDS_ISSUE: ("Embeds issue", "Embedded by"),
    RelationshipType.REFERENCES_ISSUE: ("References issue", "Referenced by"),
    RelationshipType.MENTIONS: ("Mentions", "Mentioned by"),
    RelationshipType.DOCUMENTS: ("Documents", "Documented by"),
    RelationshipType.AFFECTS: ("Affects", "Affected by"),
    RelationshipType.STATUS_OF: ("Status of", "Has status"),
    RelationshipType.DECLARES: ("Declares", "Declared by"),
    RelationshipType.DECLARES_MEMBER: ("Declares member", "Declared by"),
    RelationshipType.CONTAINS_TYPE: ("Contains type", "Contained in"),
    "CONTAINS": ("Contains", "Contained in"),
    RelationshipType.CALLS: ("Calls", "Called by"),
    RelationshipType.EXTENDS: ("Extends", "Extended by"),
    RelationshipType.IMPLEMENTS: ("Implements", "Implemented by"),
    RelationshipType.REFERENCES: ("References", "Referenced by"),
    RelationshipType.IMPORTS: ("Imports", "Imported by"),
    RelationshipType.DERIVED_FROM: ("Derived from", "Source of derivation"),
    RelationshipType.SOURCED_FROM: ("Sourced from", "Source for"),
}


class SymbolSummary(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    snapshot_id: str
    observation_id: str
    name: str
    kind: str
    source_status: Literal["source_backed", "external", "unresolved"]
    repo_id: str | None = None
    source_span: SourceSpan | None = None


class NeighborRelationship(BaseModel):
    type: str
    direction: Direction
    label: str


class Neighbor(BaseModel):
    symbol: SymbolSummary
    relationships: list[NeighborRelationship]


class ObservationNeighbors(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    symbol: SymbolSummary
    neighbors: list[Neighbor]
    # Set only when NEO4J_BROWSER_URL is configured (#213).
    graph_browser_url: str | None = None


def summarize_symbol(
    snapshot_id: str,
    observation: SnapshotEntity | SymbolQuerySymbol,
) -> SymbolSummary:
    if isinstance(observation, ExternalSymbolObservationFact):
        return SymbolSummary(
            snapshot_id=snapshot_id,
            observation_id=observation.observation_id,
            name=observation.name,
            kind="external",
            source_status="external",
        )
    unresolved = isinstance(observation, UnresolvedSymbolObservationFact)
    return SymbolSummary(
        snapshot_id=snapshot_id,
        observation_id=observation.observation_id,
        name=observation.name,
        kind=observation.kind,
        source_status="unresolved" if unresolved else "source_backed",
        repo_id=observation.repo_id,
        source_span=None if unresolved else observation.source_span,
    )


def _relationship_label(relationship_type: str, direction: Direction) -> str:
    labels = RELATIONSHIP_LABELS.get(relationship_type.upper())
    if labels is not None:
        return labels[0] if direction == "outgoing" else labels[1]
    label = " ".join(relationship_type.replace("_", " ").replace("-", " ").split())
    return label.capitalize() or "Relationship"


def describe_neighbors(
    result: RelationshipHandoffResult,
    observation_id: str,
) -> ObservationNeighbors | None:
    observations = {fact.observation_id: fact for fact in result.all_entities.values()}
    selected = observations.get(observation_id)
    if selected is None:
        return None

    grouped: dict[str, set[tuple[str, Direction]]] = defaultdict(set)
    for edge in result.all_relationships.values():
        if edge.source_observation_id == edge.target_observation_id:
            continue
        if edge.source_observation_id == observation_id:
            grouped[edge.target_observation_id].add((edge.relationship_type, "outgoing"))
        if edge.target_observation_id == observation_id:
            grouped[edge.source_observation_id].add((edge.relationship_type, "incoming"))

    summaries = []
    for neighbor_id in grouped:
        if (fact := observations.get(neighbor_id)) is None:
            raise ValueError(f"Missing observation for neighbor {neighbor_id}")
        summaries.append(summarize_symbol(fact.snapshot_id, fact))
    summaries.sort(key=lambda symbol: (symbol.name.casefold(), symbol.kind, symbol.observation_id))

    neighbors = [
        Neighbor(
            symbol=symbol,
            relationships=[
                NeighborRelationship(
                    type=relationship_type,
                    direction=direction,
                    label=_relationship_label(relationship_type, direction),
                )
                for relationship_type, direction in sorted(grouped[symbol.observation_id])
            ],
        )
        for symbol in summaries
    ]
    return ObservationNeighbors(
        symbol=summarize_symbol(selected.snapshot_id, selected), neighbors=neighbors
    )
