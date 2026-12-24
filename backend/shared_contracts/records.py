"""Typed JSON contracts shared by ingestion, graph queries, and vector indexing."""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Any, Literal, Self, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from shared_contracts.source_span import COMMIT_SHA_PATTERN, SourceSpan

SCHEMA_VERSION = "1.0.0"
Sha256Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class GraphNodeType(StrEnum):
    """Node labels used by graph query and persistence DTOs."""

    PROJECT = "Project"
    STAGE = "Stage"
    SNAPSHOT = "Snapshot"
    COMPONENT = "Component"
    COMPONENT_STATE = "ComponentState"
    CODE_GRAPH = "CodeGraph"
    FILE = "File"
    EVIDENCE = "Evidence"
    CLASS = "Class"
    INTERFACE = "Interface"
    METHOD = "Method"
    FUNCTION = "Function"
    FIELD = "Field"
    ENUM = "Enum"
    TABLE = "Table"
    DATASTORE = "Datastore"
    CODE_ENTITY = "CodeEntity"
    EXTERNAL_SYMBOL = "ExternalSymbol"
    MODULE = "Module"
    SYMBOL_OBSERVATION = "SymbolObservation"
    COMMIT = "Commit"
    ACTOR = "Actor"
    EXTERNAL_SYSTEM = "ExternalSystem"
    BOUNDED_CONTEXT = "BoundedContext"
    DEPLOYMENT_NODE = "DeploymentNode"
    MESSAGING_ROUTE = "MessagingRoute"
    JIRA_ISSUE = "JiraIssue"
    CONFLUENCE_PAGE = "ConfluencePage"
    MARKDOWN_FILE = "MarkdownFile"
    DOC_CHUNK = "DocChunk"
    MIGRATION_STATUS = "MigrationStatus"
    EXTRACTION_RUN = "ExtractionRun"


SOURCE_LOCATED_NODE_TYPES = frozenset(
    {
        GraphNodeType.CLASS,
        GraphNodeType.INTERFACE,
        GraphNodeType.METHOD,
        GraphNodeType.FUNCTION,
        GraphNodeType.FIELD,
        GraphNodeType.ENUM,
        GraphNodeType.TABLE,
        GraphNodeType.CODE_ENTITY,
        GraphNodeType.FILE,
        GraphNodeType.SYMBOL_OBSERVATION,
    }
)


class RelationshipType(StrEnum):
    """Known relationship names; unrecognized names remain valid raw strings."""

    HAS_SNAPSHOT = "HAS_SNAPSHOT"
    HAS_BASELINE = "HAS_BASELINE"
    HAS_STAGE = "HAS_STAGE"
    SELECTS_SNAPSHOT = "SELECTS_SNAPSHOT"
    HAS_COMPONENT = "HAS_COMPONENT"
    OF_COMPONENT = "OF_COMPONENT"
    AT_COMMIT = "AT_COMMIT"
    HAS_CODE_GRAPH = "HAS_CODE_GRAPH"
    HAS_FILE = "HAS_FILE"
    HAS_MEMBER = "HAS_MEMBER"
    RECORDED_BY = "RECORDED_BY"
    SCOPES = "SCOPES"
    HAS_EVIDENCE = "HAS_EVIDENCE"
    EVIDENCES = "EVIDENCES"
    CHANGED = "CHANGED"
    SAME_ENTITY_AS = "SAME_ENTITY_AS"
    PROVIDES = "PROVIDES"
    USES = "USES"
    HOSTS = "HOSTS"
    STORES = "STORES"
    PUBLISHES = "PUBLISHES"
    SUBSCRIBES = "SUBSCRIBES"
    CHILD_OF = "CHILD_OF"
    HAS_CHUNK = "HAS_CHUNK"
    EMBEDS_ISSUE = "EMBEDS_ISSUE"
    REFERENCES_ISSUE = "REFERENCES_ISSUE"
    MENTIONS = "MENTIONS"
    DOCUMENTS = "DOCUMENTS"
    AFFECTS = "AFFECTS"
    STATUS_OF = "STATUS_OF"
    DECLARES = "DECLARES"
    DECLARES_MEMBER = "DECLARES_MEMBER"
    CONTAINS_TYPE = "CONTAINS_TYPE"
    CALLS = "CALLS"
    EXTENDS = "EXTENDS"
    IMPLEMENTS = "IMPLEMENTS"
    REFERENCES = "REFERENCES"
    IMPORTS = "IMPORTS"
    DERIVED_FROM = "DERIVED_FROM"
    SOURCED_FROM = "SOURCED_FROM"
    BINDS_DATASTORE = "BINDS_DATASTORE"
    READS_TABLE = "READS_TABLE"
    WRITES_TABLE = "WRITES_TABLE"
    MAPS_TABLE = "MAPS_TABLE"
    INITIALIZES_TABLE = "INITIALIZES_TABLE"
    INITIALIZES_DATASTORE = "INITIALIZES_DATASTORE"
    UNKNOWN_DATABASE_ACCESS = "UNKNOWN_DATABASE_ACCESS"


class _ContractModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )


class Extractor(_ContractModel):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)


class MigrationMember(_ContractModel):
    """One pinned repository participating in a project milestone."""

    repo_id: str = Field(min_length=1)
    origin: Literal["legacy", "target"]
    commit_sha: str = Field(pattern=COMMIT_SHA_PATTERN)
    ref: str | None = None
    source_subdirectory: str | None = None


class MigrationStep(_ContractModel):
    """An explicitly ordered migration milestone, independent of commit time."""

    step_id: str = Field(min_length=1)
    ordinal: int = Field(ge=1)
    members: list[MigrationMember] = Field(min_length=1)


class MigrationManifest(_ContractModel):
    """Project-level input contract from the architecture identity section."""

    project_id: str = Field(min_length=1)
    steps: list[MigrationStep] = Field(min_length=1)

    @model_validator(mode="after")
    def step_ids_and_ordinals_are_unique(self) -> MigrationManifest:
        step_ids = [step.step_id for step in self.steps]
        ordinals = [step.ordinal for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("step_id values must be unique within a project")
        if len(ordinals) != len(set(ordinals)):
            raise ValueError("step ordinals must be unique within a project")
        return self


class SourceRevision(_ContractModel):
    repo_id: str = Field(min_length=1)
    commit_sha: str = Field(pattern=COMMIT_SHA_PATTERN)


class SnapshotIdentity(_ContractModel):
    """The deterministic analysis ID and the inputs that produced it."""

    source_members: list[SourceRevision] = Field(min_length=1)
    source_snapshot_id: Sha256Digest
    schema_version: Literal["1.0.0"]
    extractors: list[Extractor] = Field(min_length=1)
    extractor_set_digest: Sha256Digest
    extraction_config: dict[str, Any]
    extraction_config_digest: Sha256Digest
    snapshot_id: Sha256Digest


class _FactRecord(_ContractModel):
    schema_version: Literal["1.0.0"]
    record_type: Any

    @model_validator(mode="before")
    @classmethod
    def add_envelope_constants(cls, values: Any) -> Any:
        if isinstance(values, dict):
            # Copy so union validation does not leak defaults into later candidates.
            values = dict(values)
            if "schema_version" not in values and "schemaVersion" not in values:
                values["schema_version"] = SCHEMA_VERSION
            if "record_type" not in values and "recordType" not in values:
                record_type_values = get_args(cls.model_fields["record_type"].annotation)
                if not record_type_values:
                    raise ValueError(f"{cls.__name__} must declare a literal record_type")
                values["record_type"] = record_type_values[0]
        return values


class SymbolObservationPayload(_ContractModel):
    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    source_span: SourceSpan
    extractor: Extractor


class SymbolObservationRecord(_FactRecord):
    """Serialized envelope for a source-backed symbol fact."""

    record_type: Literal["SymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    payload: SymbolObservationPayload
    evidence_references: list[str] = Field(min_length=1)


class ExternalSymbolObservationPayload(_ContractModel):
    observation_id: str = Field(min_length=1)
    kind: Literal["external"]
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    extractor: Extractor


class ExternalSymbolObservationRecord(_FactRecord):
    """Serialized envelope for an external graph endpoint."""

    record_type: Literal["ExternalSymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    payload: ExternalSymbolObservationPayload
    evidence_references: list[str]


class UnresolvedSymbolObservationPayload(_ContractModel):
    """A graph endpoint with no verified source span."""

    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    repo_id: str | None = None
    source_file: str | None = None
    source_status: Literal["unresolved"] = "unresolved"
    extractor: Extractor


class UnresolvedSymbolObservationRecord(_FactRecord):
    record_type: Literal["UnresolvedSymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    payload: UnresolvedSymbolObservationPayload
    evidence_references: list[str] = Field(default_factory=list)


class CodeGraphPayload(_ContractModel):
    """Root of the code subgraph extracted from one pinned repository."""

    repo_id: str = Field(min_length=1)
    commit_sha: str = Field(pattern=COMMIT_SHA_PATTERN)
    member_observation_ids: list[str] = Field(default_factory=list)
    file_observation_ids: list[str] = Field(default_factory=list)
    extractor: Extractor


class CodeGraphRecord(_FactRecord):
    record_type: Literal["CodeGraph"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    payload: CodeGraphPayload
    evidence_references: list[str] = Field(default_factory=list)


class RelationshipPayload(_ContractModel):
    relationship_type: Annotated[RelationshipType | str, Field(union_mode="left_to_right")]
    source_observation_id: str = Field(min_length=1)
    target_observation_id: str = Field(min_length=1)
    evidence_ids: list[str]
    source_span: SourceSpan | None
    extractor: Extractor
    source_edge_id: str | None = None
    original_relationship_type: str | None = None
    original_edge: dict[str, Any] | None = None


class RelationshipRecord(_FactRecord):
    """Serialized envelope for a canonical graph relationship."""

    record_type: Literal["Relationship"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    payload: RelationshipPayload
    evidence_references: list[str]


class RelationshipFact(_FactRecord):
    """Canonical JSONL relationship record consumed by the graph component."""

    record_type: Literal["Relationship"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    relationship_type: Annotated[RelationshipType | str, Field(union_mode="left_to_right")]
    source_observation_id: str = Field(min_length=1)
    target_observation_id: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    source_span: SourceSpan | None = None
    source_edge_id: str | None = None
    original_relationship_type: str | None = None
    original_edge: dict[str, Any] | None = None
    extractor_name: str = Field(default="graphify", min_length=1)
    extractor_version: str = Field(default="unknown", min_length=1)

    @classmethod
    def from_json(cls, data: str) -> Self:
        """Reconstruct a fact from its canonical JSON record."""
        record = RelationshipRecord.model_validate_json(data)
        payload = record.payload
        return cls(
            schema_version=record.schema_version,
            record_type=record.record_type,
            record_id=record.record_id,
            snapshot_id=record.snapshot_id,
            relationship_type=payload.relationship_type,
            source_observation_id=payload.source_observation_id,
            target_observation_id=payload.target_observation_id,
            evidence_ids=payload.evidence_ids,
            source_span=payload.source_span,
            source_edge_id=payload.source_edge_id,
            original_relationship_type=payload.original_relationship_type,
            original_edge=payload.original_edge,
            extractor_name=payload.extractor.name,
            extractor_version=payload.extractor.version,
        )

    def to_record_dict(self) -> dict[str, Any]:
        payload = {
            "relationshipType": _relationship_value(self.relationship_type),
            "sourceObservationId": self.source_observation_id,
            "targetObservationId": self.target_observation_id,
            "evidenceIds": list(self.evidence_ids),
            "sourceSpan": (
                self.source_span.model_dump(by_alias=True, exclude_none=True)
                if self.source_span
                else None
            ),
            "extractor": {"name": self.extractor_name, "version": self.extractor_version},
        }
        if self.source_edge_id is not None:
            payload["sourceEdgeId"] = self.source_edge_id
        if self.original_relationship_type is not None:
            payload["originalRelationshipType"] = self.original_relationship_type
        if self.original_edge is not None:
            payload["originalEdge"] = dict(self.original_edge)
        record = {
            "schemaVersion": self.schema_version,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "snapshotId": self.snapshot_id,
            "payload": payload,
            "evidenceReferences": (
                [_evidence_locator(self.source_span)] if self.source_span else []
            ),
        }
        RelationshipRecord.model_validate(record)
        return record

    def to_jsonl(self) -> str:
        return json.dumps(self.to_record_dict(), ensure_ascii=False, separators=(",", ":"))


class SymbolObservationFact(_FactRecord):
    """Canonical source-backed symbol record emitted by ingestion."""

    record_type: Literal["SymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    source_span: SourceSpan
    extractor_name: str = Field(default="graphify", min_length=1)
    extractor_version: str = Field(default="unknown", min_length=1)

    @classmethod
    def from_json(cls, data: str) -> Self:
        """Reconstruct a fact from its canonical JSON record."""
        record = SymbolObservationRecord.model_validate_json(data)
        payload = record.payload
        return cls(
            schema_version=record.schema_version,
            record_type=record.record_type,
            record_id=record.record_id,
            snapshot_id=record.snapshot_id,
            observation_id=payload.observation_id,
            kind=payload.kind,
            name=payload.name,
            qualified_name=payload.qualified_name,
            repo_id=payload.repo_id,
            source_span=payload.source_span,
            extractor_name=payload.extractor.name,
            extractor_version=payload.extractor.version,
        )

    def to_record_dict(self) -> dict[str, Any]:
        record = {
            "schemaVersion": self.schema_version,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "snapshotId": self.snapshot_id,
            "payload": {
                "observationId": self.observation_id,
                "kind": self.kind,
                "name": self.name,
                "qualifiedName": self.qualified_name,
                "repoId": self.repo_id,
                "sourceSpan": self.source_span.model_dump(by_alias=True, exclude_none=True),
                "extractor": {"name": self.extractor_name, "version": self.extractor_version},
            },
            "evidenceReferences": [_evidence_locator(self.source_span)],
        }
        SymbolObservationRecord.model_validate(record)
        return record

    def to_jsonl(self) -> str:
        return json.dumps(self.to_record_dict(), ensure_ascii=False, separators=(",", ":"))


class ExternalSymbolObservationFact(_FactRecord):
    """A named external graph endpoint with no source location in this snapshot."""

    record_type: Literal["ExternalSymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    observation_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    extractor_name: str = Field(default="graphify", min_length=1)
    extractor_version: str = Field(default="unknown", min_length=1)

    @classmethod
    def from_json(cls, data: str) -> Self:
        """Reconstruct a fact from its canonical JSON record."""
        record = ExternalSymbolObservationRecord.model_validate_json(data)
        payload = record.payload
        return cls(
            schema_version=record.schema_version,
            record_type=record.record_type,
            record_id=record.record_id,
            snapshot_id=record.snapshot_id,
            observation_id=payload.observation_id,
            name=payload.name,
            qualified_name=payload.qualified_name,
            extractor_name=payload.extractor.name,
            extractor_version=payload.extractor.version,
        )

    def to_record_dict(self) -> dict[str, Any]:
        record = {
            "schemaVersion": self.schema_version,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "snapshotId": self.snapshot_id,
            "payload": {
                "observationId": self.observation_id,
                "kind": "external",
                "name": self.name,
                "qualifiedName": self.qualified_name,
                "extractor": {"name": self.extractor_name, "version": self.extractor_version},
            },
            "evidenceReferences": [],
        }
        ExternalSymbolObservationRecord.model_validate(record)
        return record

    def to_jsonl(self) -> str:
        return json.dumps(self.to_record_dict(), ensure_ascii=False, separators=(",", ":"))


class UnresolvedSymbolObservationFact(_FactRecord):
    """Canonical endpoint record for a non-external node without a source span."""

    record_type: Literal["UnresolvedSymbolObservation"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    repo_id: str | None = None
    source_file: str | None = None
    extractor_name: str = Field(default="graphify", min_length=1)
    extractor_version: str = Field(default="unknown", min_length=1)

    @classmethod
    def from_json(cls, data: str) -> Self:
        """Reconstruct a fact from its canonical JSON record."""
        record = UnresolvedSymbolObservationRecord.model_validate_json(data)
        payload = record.payload
        return cls(
            schema_version=record.schema_version,
            record_type=record.record_type,
            record_id=record.record_id,
            snapshot_id=record.snapshot_id,
            observation_id=payload.observation_id,
            kind=payload.kind,
            name=payload.name,
            qualified_name=payload.qualified_name,
            repo_id=payload.repo_id,
            source_file=payload.source_file,
            extractor_name=payload.extractor.name,
            extractor_version=payload.extractor.version,
        )

    def to_record_dict(self) -> dict[str, Any]:
        payload = {
            "observationId": self.observation_id,
            "kind": self.kind,
            "name": self.name,
            "qualifiedName": self.qualified_name,
            "repoId": self.repo_id,
            "sourceFile": self.source_file,
            "sourceStatus": "unresolved",
            "extractor": {"name": self.extractor_name, "version": self.extractor_version},
        }
        record = {
            "schemaVersion": self.schema_version,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "snapshotId": self.snapshot_id,
            "payload": {key: value for key, value in payload.items() if value is not None},
            "evidenceReferences": [],
        }
        UnresolvedSymbolObservationRecord.model_validate(record)
        return record

    def to_jsonl(self) -> str:
        return json.dumps(self.to_record_dict(), ensure_ascii=False, separators=(",", ":"))


class CodeGraphFact(_FactRecord):
    """Canonical per-repository code graph root emitted by ingestion."""

    record_type: Literal["CodeGraph"]
    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    commit_sha: str = Field(pattern=COMMIT_SHA_PATTERN)
    member_observation_ids: list[str] = Field(default_factory=list)
    file_observation_ids: list[str] = Field(default_factory=list)
    extractor_name: str = Field(default="graphify", min_length=1)
    extractor_version: str = Field(default="unknown", min_length=1)

    def to_record_dict(self) -> dict[str, Any]:
        record = {
            "schemaVersion": self.schema_version,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "snapshotId": self.snapshot_id,
            "payload": {
                "repoId": self.repo_id,
                "commitSha": self.commit_sha,
                "memberObservationIds": list(self.member_observation_ids),
                "fileObservationIds": list(self.file_observation_ids),
                "extractor": {"name": self.extractor_name, "version": self.extractor_version},
            },
            "evidenceReferences": [],
        }
        CodeGraphRecord.model_validate(record)
        return record

    def to_jsonl(self) -> str:
        return json.dumps(self.to_record_dict(), ensure_ascii=False, separators=(",", ":"))


class GraphNode(_ContractModel):
    """Serialized graph node envelope shared by persistence and query layers."""

    id: str = Field(min_length=1)
    label: GraphNodeType
    name: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_span_for_source_located_nodes(self) -> GraphNode:
        if self.label in SOURCE_LOCATED_NODE_TYPES:
            raw_span = self.properties.get("sourceSpan", self.properties.get("source_span"))
            if raw_span is None:
                raise ValueError(f"{self.label.value} graph nodes require source_span")
            SourceSpan.model_validate(raw_span)
        return self


class GraphEdge(_ContractModel):
    """Typed edge shape used by graph persistence and query results."""

    id: str = Field(min_length=1)
    relationship_type: Annotated[RelationshipType | str, Field(union_mode="left_to_right")]
    source_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    properties: dict[str, Any] = Field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        """Serialize an edge using the canonical graph-store field names."""
        return {
            "id": self.id,
            "sourceId": self.source_id,
            "targetId": self.target_id,
            "relationshipType": _relationship_value(self.relationship_type),
            "properties": dict(self.properties),
        }


class SymbolQuerySymbol(_ContractModel):
    """One typed query row retaining the canonical observation's evidence."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    source_span: SourceSpan

    @model_validator(mode="after")
    def repository_matches_source_span(self) -> SymbolQuerySymbol:
        if self.repo_id != self.source_span.repo_id:
            raise ValueError("repo_id must match source_span.repo_id")
        return self


class SymbolQueryResult(_ContractModel):
    """Issue #23 query envelope with typed, source-pinned symbol entries."""

    step_id: str = Field(min_length=1)
    component: str = Field(min_length=1)
    symbols: list[SymbolQuerySymbol]
    total_symbols: int = Field(ge=0)

    @model_validator(mode="after")
    def total_matches_symbols(self) -> SymbolQueryResult:
        if self.total_symbols != len(self.symbols):
            raise ValueError("total_symbols must equal the number of symbols")
        return self


class Chunker(_ContractModel):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)


class Embedding(_ContractModel):
    model_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    settings: dict[str, Any] = Field(default_factory=dict)
    dimensions: int = Field(ge=1)
    vector: list[float] = Field(min_length=1)

    @model_validator(mode="after")
    def dimensions_match_vector(self) -> Embedding:
        if len(self.vector) != self.dimensions:
            raise ValueError("dimensions must equal the embedding vector length")
        return self


class VectorDocumentPayload(_ContractModel):
    text: str = Field(min_length=1)
    content_hash: Sha256Digest
    source_span: SourceSpan
    language: str | None = None
    symbol_kind: str | None = None
    qualified_name: str | None = None
    chunker: Chunker
    embedding: Embedding | None = None


class VectorDocumentRecord(_FactRecord):
    """Source-grounded chunk to embed or store in a future vector database."""

    record_type: Literal["VectorDocument"]
    record_id: Sha256Digest
    snapshot_id: Sha256Digest
    payload: VectorDocumentPayload
    evidence_references: list[str] = Field(min_length=1)


class SnapshotSelector(_ContractModel):
    """One explicit side of a comparison, scoped to a selected origin."""

    origin: Literal["legacy", "target"]
    snapshot_id: Sha256Digest


class CompareRequest(_ContractModel):
    """Pinned comparison request shape from the architecture's MCP contract."""

    project_id: str = Field(min_length=1)
    step_id: str = Field(min_length=1)
    old: SnapshotSelector
    new: SnapshotSelector
    scope: dict[str, Any]
    accepted_mapping_digest: Sha256Digest | None = None


class ComparisonChange(_ContractModel):
    """One evidence-backed change with optional old/new source locations."""

    change_kind: str = Field(min_length=1)
    old_source_span: SourceSpan | None = None
    new_source_span: SourceSpan | None = None
    symbol_observation_ids: list[str] = Field(default_factory=list)
    diff_evidence: list[str] = Field(default_factory=list)
    relevant_commits: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ComparisonResult(_ContractModel):
    """Ready or pending result for one explicitly selected snapshot pair."""

    comparison_id: Sha256Digest
    contract_version: str = Field(min_length=1)
    comparison_policy_version: str = Field(min_length=1)
    old: SnapshotSelector
    new: SnapshotSelector
    lineage_mode: Literal["ancestor_range", "divergent", "separate_repositories"]
    changes: list[ComparisonChange]
    commit_evidence: list[str] = Field(default_factory=list)
    accepted_mappings: list[str] = Field(default_factory=list)
    coverage: dict[str, Any]
    limitations: list[str] = Field(default_factory=list)
    state: Literal["ready", "queued", "incomplete", "failed"]


CoverageStatus = Literal["complete", "partial", "unknown"]


class ExtractionCoverage(_ContractModel):
    """Explicit file, symbol, and issue coverage recorded for an extraction."""

    status: CoverageStatus
    selected_file_count: int | None = Field(default=None, ge=0)
    covered_file_count: int = Field(default=0, ge=0)
    uncovered_file_count: int | None = Field(default=None, ge=0)
    skipped_file_count: int | None = Field(default=None, ge=0)
    entity_count: int = Field(default=0, ge=0)
    symbol_count: int = Field(default=0, ge=0)
    external_symbol_count: int = Field(default=0, ge=0)
    unresolved_symbol_count: int = Field(default=0, ge=0)
    relationship_count: int = Field(default=0, ge=0)
    relationship_issue_count: int = Field(default=0, ge=0)
    handoff_issue_count: int = Field(default=0, ge=0)
    loaded_by_language: dict[str, int] = Field(default_factory=dict)
    skipped_by_reason: dict[str, int] = Field(default_factory=dict)
    failed_sources: dict[str, list[str]] = Field(default_factory=dict)
    uncovered_files: dict[str, list[str]] = Field(default_factory=dict)


def _require_non_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("must not be empty")
    return stripped


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class ProjectContext(_ContractModel):
    """System-level project identity when explicitly known."""

    project_id: str = Field(min_length=1)
    name: str | None = None
    source: str | None = None
    public_url: str | None = None

    @field_validator("project_id")
    @classmethod
    def _validate_project_id(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("name", "source", "public_url")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class StageContext(_ContractModel):
    """Migration stage identity, distinct from analysis snapshot identity."""

    stage_key: str = Field(min_length=1)
    stage_id: str = Field(min_length=1)
    step_id: str = Field(min_length=1)
    project_id: str | None = None
    ordinal: int | None = Field(default=None, ge=1)
    umbrella_ref: str | None = None
    umbrella_commit_sha: str | None = Field(default=None, pattern=COMMIT_SHA_PATTERN)

    @field_validator("stage_key", "stage_id", "step_id")
    @classmethod
    def _validate_required_ids(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("project_id", "umbrella_ref")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ComponentContext(_ContractModel):
    """Component and snapshot-scoped component-state context."""

    repo_id: str = Field(min_length=1)
    commit_sha: str | None = Field(default=None, pattern=COMMIT_SHA_PATTERN)
    ref: str | None = None
    origin: Literal["legacy", "target"] | None = None
    migration_role: Literal["legacy", "target", "transition", "unknown"] | None = None
    public_url: str | None = None
    selected_file_count: int | None = Field(default=None, ge=0)
    covered_file_count: int = Field(default=0, ge=0)
    uncovered_file_count: int | None = Field(default=None, ge=0)
    symbol_count: int = Field(default=0, ge=0)
    unresolved_symbol_count: int = Field(default=0, ge=0)
    coverage_status: CoverageStatus = "unknown"
    missing_context: list[str] = Field(default_factory=list)


class FileContext(_ContractModel):
    """Reconciled source-file inventory and extraction status within a snapshot."""

    file_id: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    name: str = Field(min_length=1)
    commit_sha: str | None = Field(default=None, pattern=COMMIT_SHA_PATTERN)
    language: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    content_sha256: str | None = None
    public_url: str | None = None
    github_url: str | None = None
    extraction_status: Literal["extracted", "unextracted", "observed_only"]
    symbol_count: int = Field(default=0, ge=0)
    declared_observation_ids: list[str] = Field(default_factory=list)
    source_span: SourceSpan | None = None


class EvidenceContext(_ContractModel):
    """Verifiable source, file, or commit evidence attached to graph facts."""

    evidence_id: str = Field(min_length=1)
    kind: Literal["source_span", "source_file", "commit", "reference"]
    locator: str = Field(min_length=1)
    repo_id: str | None = None
    commit_sha: str | None = Field(default=None, pattern=COMMIT_SHA_PATTERN)
    path: str | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    start_column: int | None = Field(default=None, ge=0)
    end_column: int | None = Field(default=None, ge=0)
    github_url: str | None = None
    observation_ids: list[str] = Field(default_factory=list)
    file_ids: list[str] = Field(default_factory=list)
    component_repo_ids: list[str] = Field(default_factory=list)
    relationship_record_ids: list[str] = Field(default_factory=list)
    relationship_source_observation_ids: list[str] = Field(default_factory=list)


class CodeGraphContext(_ContractModel):
    """Component code-graph root and its member/file observation IDs."""

    record_id: Sha256Digest
    snapshot_id: str = Field(min_length=1)
    repo_id: str = Field(min_length=1)
    commit_sha: str | None = Field(default=None, pattern=COMMIT_SHA_PATTERN)
    member_observation_ids: list[str] = Field(default_factory=list)
    file_observation_ids: list[str] = Field(default_factory=list)
    extractor: Extractor


class GraphContext(_ContractModel):
    """Extended project, stage, component, snapshot, file, and evidence context."""

    schema_version: Literal["1.0.0"] = SCHEMA_VERSION
    snapshot_id: str = Field(min_length=1)
    analysis_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    project: ProjectContext | None = None
    stage: StageContext | None = None
    snapshot_identity: SnapshotIdentity | None = None
    components: list[ComponentContext] = Field(default_factory=list)
    code_graphs: list[CodeGraphContext] = Field(default_factory=list)
    files: list[FileContext] = Field(default_factory=list)
    evidences: list[EvidenceContext] = Field(default_factory=list)
    coverage: ExtractionCoverage
    missing_context: list[str] = Field(default_factory=list)


DatabaseAccessKind = Literal["read", "write", "mapping_only", "init", "unknown"]
DatastoreResolutionStatus = Literal["resolved", "unresolved", "ambiguous", "unsupported"]
TableNamingSource = Literal[
    "explicit",
    "jpa_default",
    "sql",
    "nosql_default",
    "annotation",
    "config",
]
TableResourceKind = Literal["table", "collection", "keyspace", "bucket", "prefix", "unknown"]


class DatastoreContext(_ContractModel):
    """Snapshot-scoped datastore endpoint resolved from runtime configuration or DDL."""

    datastore_id: str = Field(min_length=1)
    datastore_key: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    database_name: str | None = None
    canonical_database_name: str | None = None
    container_name: str | None = None
    repo_id: str | None = None
    resolution_status: DatastoreResolutionStatus
    resolution_reason: str | None = None
    raw_locator: str | None = None
    unresolved_placeholders: list[str] = Field(default_factory=list)
    evidence_spans: list[SourceSpan] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_locators: list[str] = Field(default_factory=list)


class DatastoreBindingContext(_ContractModel):
    """Component-to-datastore configuration binding within a snapshot."""

    record_id: Sha256Digest
    repo_id: str = Field(min_length=1)
    datastore_id: str = Field(min_length=1)
    datastore_key: str = Field(min_length=1)
    binding_name: str = Field(min_length=1)
    jndi_name: str | None = None
    persistence_unit: str | None = None
    resolution_status: DatastoreResolutionStatus
    resolution_reason: str | None = None
    raw_locator: str | None = None
    unresolved_placeholders: list[str] = Field(default_factory=list)
    file_ids: list[str] = Field(default_factory=list)
    evidence_spans: list[SourceSpan] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_locators: list[str] = Field(default_factory=list)


class TableContext(_ContractModel):
    """Snapshot-scoped physical or mapped database table belonging to one datastore."""

    table_id: str = Field(min_length=1)
    table_key: str = Field(min_length=1)
    datastore_id: str = Field(min_length=1)
    datastore_key: str = Field(min_length=1)
    name: str = Field(min_length=1)
    canonical_name: str = Field(min_length=1)
    schema_name: str | None = None
    naming_source: TableNamingSource
    resource_kind: TableResourceKind = "table"
    resolution_status: DatastoreResolutionStatus
    entity_names: list[str] = Field(default_factory=list)
    evidence_spans: list[SourceSpan] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_locators: list[str] = Field(default_factory=list)


class DatabaseAccessFact(_ContractModel):
    """Classified database access, mapping, initialization, or unknown operation fact."""

    record_id: Sha256Digest
    repo_id: str = Field(min_length=1)
    access_kind: DatabaseAccessKind
    operations: list[str] = Field(min_length=1)
    resolution_status: DatastoreResolutionStatus
    resolution_reason: str | None = None
    datastore_id: str = Field(min_length=1)
    datastore_key: str = Field(min_length=1)
    table_id: str | None = None
    table_key: str | None = None
    symbol_observation_id: str | None = None
    file_id: str | None = None
    query_names: list[str] = Field(default_factory=list)
    entity_names: list[str] = Field(default_factory=list)
    source_span: SourceSpan
    evidence_spans: list[SourceSpan] = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    evidence_locators: list[str] = Field(min_length=1)


class DatabaseAccessGraph(_ContractModel):
    """Canonical extracted database access subgraph for one analysis snapshot."""

    schema_version: Literal["1.0.0"] = SCHEMA_VERSION
    record_type: Literal["DatabaseAccessGraph"] = "DatabaseAccessGraph"
    snapshot_id: str = Field(min_length=1)
    extractor: Extractor
    datastores: list[DatastoreContext] = Field(default_factory=list)
    bindings: list[DatastoreBindingContext] = Field(default_factory=list)
    tables: list[TableContext] = Field(default_factory=list)
    accesses: list[DatabaseAccessFact] = Field(default_factory=list)


def _evidence_locator(span: SourceSpan) -> str:
    return f"git:{span.repo_id}@{span.commit_sha}:{span.path}#L{span.start_line}-L{span.end_line}"


def _relationship_value(value: RelationshipType | str) -> str:
    return value.value if isinstance(value, RelationshipType) else value
