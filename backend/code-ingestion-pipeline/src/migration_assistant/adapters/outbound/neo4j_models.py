"""Declarative Neo4j node, edge, and constraint models shared across outbound writers."""

from __future__ import annotations

from migration_assistant.adapters.outbound.neo4j_store import (
    EdgeModel,
    NodeModel,
    UniqueConstraint,
)
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import GraphNodeType, RelationshipType

OBSERVATION_LABEL = "Observation"

# Core node models (snapshot-scoped vs. cross-snapshot entities).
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
DATASTORE = NodeModel(GraphNodeType.DATASTORE, (GraphKey.SNAPSHOT_ID, GraphKey.DATASTORE_ID))
TABLE = NodeModel(GraphNodeType.TABLE, (GraphKey.SNAPSHOT_ID, GraphKey.TABLE_ID))

# Core edge models.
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
SCOPES_OBSERVATION = EdgeModel(
    RelationshipType.SCOPES, SNAPSHOT, OBSERVATION, (GraphKey.SNAPSHOT_ID,)
)
HAS_MEMBER_OBSERVATION = EdgeModel(
    RelationshipType.HAS_MEMBER, CODE_GRAPH, OBSERVATION, (GraphKey.SNAPSHOT_ID,)
)
DECLARES_OBSERVATION = EdgeModel(
    RelationshipType.DECLARES, FILE, OBSERVATION, (GraphKey.SNAPSHOT_ID,)
)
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

# Database access edge models (#183).
SCOPES_DATASTORE = EdgeModel(RelationshipType.SCOPES, SNAPSHOT, DATASTORE, (GraphKey.SNAPSHOT_ID,))
SCOPES_TABLE = EdgeModel(RelationshipType.SCOPES, SNAPSHOT, TABLE, (GraphKey.SNAPSHOT_ID,))
DATASTORE_STORES_TABLE = EdgeModel(
    RelationshipType.STORES, DATASTORE, TABLE, (GraphKey.SNAPSHOT_ID,)
)
EVIDENCES_DATASTORE = EdgeModel(
    RelationshipType.EVIDENCES, EVIDENCE, DATASTORE, (GraphKey.SNAPSHOT_ID,)
)
EVIDENCES_TABLE = EdgeModel(RelationshipType.EVIDENCES, EVIDENCE, TABLE, (GraphKey.SNAPSHOT_ID,))
COMPONENT_BINDS_DATASTORE = EdgeModel(
    RelationshipType.BINDS_DATASTORE,
    COMPONENT_STATE,
    DATASTORE,
    (GraphKey.SNAPSHOT_ID, GraphKey.BINDING_NAME),
)
FILE_BINDS_DATASTORE = EdgeModel(
    RelationshipType.BINDS_DATASTORE,
    FILE,
    DATASTORE,
    (GraphKey.SNAPSHOT_ID, GraphKey.BINDING_NAME),
)

OBSERVATION_CONSTRAINT = UniqueConstraint(
    "observation_identity", OBSERVATION.label, OBSERVATION.key_fields
)
CONTEXT_CONSTRAINTS: tuple[UniqueConstraint, ...] = (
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
DATABASE_CONSTRAINTS: tuple[UniqueConstraint, ...] = (
    UniqueConstraint("datastore_identity", DATASTORE.label, DATASTORE.key_fields),
    UniqueConstraint("table_identity", TABLE.label, TABLE.key_fields),
)
ALL_CORE_CONSTRAINTS: tuple[UniqueConstraint, ...] = (OBSERVATION_CONSTRAINT, *CONTEXT_CONSTRAINTS)
