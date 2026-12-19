"""Facade coordinating observation, relationship, and extended graph context persistence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, LiteralString

from neo4j import Driver, ManagedTransaction

from migration_assistant.adapters.outbound.neo4j_context import (
    associate_persisted_snapshot,
    delete_snapshot_context,
    merge_context_tx,
    persist_context,
    prepare_context_payload,
    read_snapshot_context,
    resolve_context,
)
from migration_assistant.adapters.outbound.neo4j_database import (
    Neo4jDatabaseWriter,
    delete_snapshot_database_facts,
)
from migration_assistant.adapters.outbound.neo4j_models import ALL_CORE_CONSTRAINTS
from migration_assistant.adapters.outbound.neo4j_observations import (
    EntityFact,
    delete_snapshot_observations,
    group_entities,
    load_entities,
    load_observation_neighbors,
    load_relationships,
    prepare_relationships,
    write_snapshot_observations,
)
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.sources import SourceFile
from shared_contracts.records import (
    CodeGraphContext,
    CodeGraphRecord,
    DatabaseAccessGraph,
    DatabaseAccessKind,
    GraphContext,
    RelationshipFact,
    SnapshotIdentity,
)


class Neo4jPersistenceWriter:
    """Thin facade orchestrating core observation and extended context persistence."""

    def __init__(self, driver: Driver, *, database: str = "neo4j") -> None:
        self.driver = driver
        self._store = Neo4jGraphStore(driver, database=database)
        self._database_writer = Neo4jDatabaseWriter(driver, database=database, store=self._store)

    def persist_handoff(
        self,
        handoff: RelationshipHandoffResult,
        *,
        context: GraphContext | None = None,
    ) -> None:
        """Atomically replace the observation and context subgraph for this snapshot."""
        grouped = group_entities(handoff)
        relationships = prepare_relationships(handoff)
        resolved_context = resolve_context(handoff, context)

        self._store.ensure_constraints(ALL_CORE_CONSTRAINTS)
        self._store.ensure_relationship_constraints(
            row["relationship_type"] for row in relationships
        )

        context_payload = prepare_context_payload(resolved_context)
        self._store.execute_write(
            self._replace_snapshot,
            handoff.snapshot_id,
            grouped,
            relationships,
            context_payload,
        )

    def persist_context(self, context: GraphContext) -> None:
        """Idempotently write or associate extended context without deleting existing code facts."""
        persist_context(self._store, context)

    def persist_database_access(self, graph: DatabaseAccessGraph) -> None:
        """Persist database mappings, queries, accesses, and datastore bindings additively."""
        self._database_writer.persist_database_access(graph)

    def load_database_access(self, snapshot_id: str) -> DatabaseAccessGraph:
        """Read persisted database access facts, tables, bindings, and datastores."""
        return self._database_writer.load_database_access(snapshot_id)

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
        """Query database table access paths connected to component and symbol observations."""
        return self._database_writer.query_component_table_access(
            snapshot_id,
            repo_id=repo_id,
            datastore_kind=datastore_kind,
            access_kinds=access_kinds,
            table_canonical_name=table_canonical_name,
            resolved_only=resolved_only,
        )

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
        umbrella_ref: str | None = None,
        umbrella_commit_sha: str | None = None,
        snapshot_identity: SnapshotIdentity | None = None,
        code_graphs: Sequence[CodeGraphRecord | CodeGraphContext] = (),
        sources: Sequence[Mapping[str, Any] | SourceFile] = (),
        run_id: str | None = None,
        failed_sources: Mapping[str, Sequence[str]] | None = None,
        relationship_issue_count: int | None = None,
        handoff_issue_count: int | None = None,
        origin_overrides: Mapping[str, str] | None = None,
        migration_role_overrides: Mapping[str, str] | None = None,
        origin_fallbacks: Mapping[str, str] | None = None,
        migration_role_fallbacks: Mapping[str, str] | None = None,
        ref_overrides: Mapping[str, str] | None = None,
        public_url_overrides: Mapping[str, str] | None = None,
        commit_overrides: Mapping[str, str] | None = None,
        skipped_file_count: int | None = None,
        skipped_by_reason: Mapping[str, int] | None = None,
        loaded_by_language: Mapping[str, int] | None = None,
        has_run_metadata: bool | None = None,
    ) -> GraphContext:
        """Associate persisted Neo4j facts with extended project/component/snapshot context."""
        return associate_persisted_snapshot(
            self._store,
            snapshot_id,
            project_id=project_id,
            project_name=project_name,
            project_source=project_source,
            project_public_url=project_public_url,
            stage_id=stage_id,
            ordinal=ordinal,
            umbrella_ref=umbrella_ref,
            umbrella_commit_sha=umbrella_commit_sha,
            snapshot_identity=snapshot_identity,
            code_graphs=code_graphs,
            sources=sources,
            run_id=run_id,
            failed_sources=failed_sources,
            relationship_issue_count=relationship_issue_count,
            handoff_issue_count=handoff_issue_count,
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
            origin_fallbacks=origin_fallbacks,
            migration_role_fallbacks=migration_role_fallbacks,
            ref_overrides=ref_overrides,
            public_url_overrides=public_url_overrides,
            commit_overrides=commit_overrides,
            skipped_file_count=skipped_file_count,
            skipped_by_reason=skipped_by_reason,
            loaded_by_language=loaded_by_language,
            has_run_metadata=has_run_metadata,
            load_entities_fn=self.load_entities,
            load_relationships_fn=self.load_relationships,
            load_snapshot_context_fn=self.load_snapshot_context,
            persist_context_fn=self.persist_context,
        )

    def load_snapshot_context(self, snapshot_id: str) -> dict[str, Any]:
        """Read persisted project, stage, snapshot, component, file, and evidence context."""
        return read_snapshot_context(self._store, snapshot_id)

    def load_entities(self, snapshot_id: str) -> dict[str, EntityFact]:
        """Read one snapshot into the same fact dictionary shape as all_entities."""
        return load_entities(self._store, snapshot_id)

    def load_relationships(self, snapshot_id: str) -> dict[str, RelationshipFact]:
        """Reconstruct one snapshot's relationship facts from edges and their endpoints."""
        return load_relationships(self._store, snapshot_id)

    def load_observation_neighbors(
        self, snapshot_id: str, observation_id: str
    ) -> RelationshipHandoffResult:
        """Read the selected observation and its incident facts in one snapshot."""
        return load_observation_neighbors(self._store, snapshot_id, observation_id)

    @staticmethod
    def _replace_snapshot(
        tx: ManagedTransaction,
        snapshot_id: str,
        grouped: dict[LiteralString, list[dict[str, Any]]],
        relationships: list[dict[str, Any]],
        context_payload: dict[str, Any],
    ) -> None:
        delete_snapshot_database_facts(tx, snapshot_id)
        delete_snapshot_context(tx, snapshot_id)
        delete_snapshot_observations(tx, snapshot_id)
        write_snapshot_observations(tx, snapshot_id, grouped, relationships)
        merge_context_tx(tx, context_payload, replace_props=True)
