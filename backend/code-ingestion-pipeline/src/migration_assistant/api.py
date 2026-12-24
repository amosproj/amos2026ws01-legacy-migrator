"""Python entry points for ingestion, handoff persistence, context association, and reads."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from neo4j import Driver, GraphDatabase

from migration_assistant.adapters.outbound.database_access import extract_database_access
from migration_assistant.adapters.outbound.git.local_git import LocalGitAdapter
from migration_assistant.adapters.outbound.git.source_loader import load_sources
from migration_assistant.adapters.outbound.graphify import GraphifyAdapter
from migration_assistant.adapters.outbound.graphify_relationships import write_relationship_handoff
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.adapters.outbound.pipeline_storage import LocalPipelineStorage
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.application.graph_context import (
    build_context_from_handoff_dir,
    load_handoff_context_inputs,
)
from migration_assistant.application.pipeline import PipelineService
from migration_assistant.domain.pipeline import (
    HandoffImportError,
    PipelineResult,
    RelationshipHandoffResult,
)
from migration_assistant.domain.reference_source import ReferenceSourceConfig
from migration_assistant.domain.sources import LoadResult, SourceFile
from shared_contracts.records import DatabaseAccessGraph, GraphContext, SnapshotIdentity

__all__ = [
    "associate_snapshot_context",
    "extract_database_access",
    "ingest_step",
    "load_database_access",
    "load_observation_neighbors",
    "load_snapshot",
    "load_snapshot_context",
    "open_graph_driver",
    "persist_database_access",
    "persist_handoff",
]


def ingest_step(
    config: ReferenceSourceConfig,
    output_dir: Path,
    *,
    source_export: Path | None = None,
    on_loaded: Callable[[LoadResult], None] | None = None,
    progress: Callable[[str], None] | None = None,
) -> PipelineResult:
    """Generate and persist the stage selected by config, returning its run result."""
    with _persistence_writer() as writer:
        service = PipelineService(
            git_repo=LocalGitAdapter(),
            source_loader=load_sources,
            graph_builder=GraphifyAdapter(),
            handoff_writer=write_relationship_handoff,
            storage=LocalPipelineStorage(),
            persistence_writer=writer,
        )
        return service.run(
            config,
            output_dir,
            source_export=source_export,
            on_loaded=on_loaded,
            progress=progress,
        )


def persist_handoff(
    handoff_dir: Path,
    *,
    project_id: str | None = None,
    project_name: str | None = None,
    project_source: str | None = None,
    project_public_url: str | None = None,
    stage_id: str | None = None,
    ordinal: int | None = None,
) -> RelationshipHandoffResult:
    """Persist valid facts and extended context from an existing run."""
    handoff = read_relationship_handoff(handoff_dir)
    if not handoff.all_entities:
        raise HandoffImportError(handoff_dir, handoff.issues)
    context = build_context_from_handoff_dir(
        handoff_dir,
        handoff,
        project_id=project_id,
        project_name=project_name,
        project_source=project_source,
        project_public_url=project_public_url,
        stage_id=stage_id,
        ordinal=ordinal,
    )
    database_access = _load_or_extract_database_access(handoff_dir, handoff)
    with _persistence_writer() as writer:
        writer.persist_handoff(handoff, context=context)
        if database_access is not None:
            writer.persist_database_access(database_access)
    return handoff


def associate_snapshot_context(
    snapshot_id: str,
    *,
    handoff_dir: Path | None = None,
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
    """Associate an already-persisted snapshot in Neo4j with extended graph context."""
    clean_snapshot_id = snapshot_id.strip()
    if not clean_snapshot_id:
        raise ValueError("snapshot_id must not be blank")

    if handoff_dir is not None:
        inputs = load_handoff_context_inputs(
            handoff_dir,
            expected_snapshot_id=clean_snapshot_id,
            project_id=project_id,
            project_name=project_name,
            project_source=project_source,
            project_public_url=project_public_url,
            stage_id=stage_id,
            ordinal=ordinal,
            snapshot_identity=snapshot_identity,
            sources=sources,
            run_id=run_id,
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
        )
        with _persistence_writer() as writer:
            return writer.associate_persisted_snapshot(
                clean_snapshot_id,
                project_id=inputs.project_id,
                project_name=inputs.project_name,
                project_source=inputs.project_source,
                project_public_url=inputs.project_public_url,
                stage_id=inputs.stage_id,
                ordinal=inputs.ordinal,
                umbrella_ref=inputs.umbrella_ref,
                umbrella_commit_sha=inputs.umbrella_commit_sha,
                snapshot_identity=inputs.snapshot_identity,
                code_graphs=inputs.code_graphs,
                sources=inputs.sources,
                run_id=inputs.run_id,
                failed_sources=inputs.failed_sources,
                relationship_issue_count=inputs.relationship_issue_count,
                handoff_issue_count=inputs.handoff_issue_count,
                origin_overrides=inputs.origin_overrides,
                migration_role_overrides=inputs.migration_role_overrides,
                origin_fallbacks=inputs.origin_fallbacks,
                migration_role_fallbacks=inputs.migration_role_fallbacks,
                ref_overrides=inputs.ref_overrides,
                public_url_overrides=inputs.public_url_overrides,
                commit_overrides=inputs.commit_overrides,
                skipped_file_count=inputs.skipped_file_count,
                skipped_by_reason=inputs.skipped_by_reason,
                loaded_by_language=inputs.loaded_by_language,
                has_run_metadata=inputs.has_run_metadata,
            )

    with _persistence_writer() as writer:
        return writer.associate_persisted_snapshot(
            clean_snapshot_id,
            project_id=project_id,
            project_name=project_name,
            project_source=project_source,
            project_public_url=project_public_url,
            stage_id=stage_id,
            ordinal=ordinal,
            snapshot_identity=snapshot_identity,
            sources=sources,
            run_id=run_id,
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
        )


def load_snapshot(snapshot_id: str, *, driver: Driver | None = None) -> RelationshipHandoffResult:
    """Load entities and relationships; absent snapshots return empty dictionaries."""
    with _persistence_writer(driver) as writer:
        entities = writer.load_entities(snapshot_id)
        relationships = writer.load_relationships(snapshot_id)
    return RelationshipHandoffResult(
        entity_count=len(entities),
        relationship_count=len(relationships),
        snapshot_id=snapshot_id,
        all_entities=entities,
        all_relationships=relationships,
    )


def load_observation_neighbors(
    snapshot_id: str, observation_id: str, *, driver: Driver | None = None
) -> RelationshipHandoffResult:
    """Load one observation and its direct neighbors from the requested snapshot."""
    with _persistence_writer(driver) as writer:
        return writer.load_observation_neighbors(snapshot_id, observation_id)


def load_snapshot_context(snapshot_id: str) -> dict[str, Any]:
    """Read the persisted project, stage, component, file, and evidence context."""
    with _persistence_writer() as writer:
        return writer.load_snapshot_context(snapshot_id)


def persist_database_access(graph: DatabaseAccessGraph, *, driver: Driver | None = None) -> None:
    """Persist an extracted DatabaseAccessGraph additively into Neo4j."""
    with _persistence_writer(driver) as writer:
        writer.persist_database_access(graph)


def load_database_access(snapshot_id: str, *, driver: Driver | None = None) -> DatabaseAccessGraph:
    """Read persisted database access facts, tables, bindings, and datastores."""
    with _persistence_writer(driver) as writer:
        return writer.load_database_access(snapshot_id)


def _load_or_extract_database_access(
    handoff_dir: Path, handoff: RelationshipHandoffResult
) -> DatabaseAccessGraph | None:
    db_path = handoff_dir / "database-access.json"
    if db_path.is_file():
        return DatabaseAccessGraph.model_validate_json(db_path.read_text(encoding="utf-8"))
    sources_path = handoff_dir / "sources.jsonl"
    if sources_path.is_file():
        rows = [
            json.loads(line)
            for line in sources_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if rows:
            return extract_database_access(
                snapshot_id=handoff.snapshot_id,
                sources=rows,
                entities=handoff.all_entities,
            )
    return None


def open_graph_driver() -> Driver:
    """Create a driver for the configured graph without connecting until the first read."""
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    return GraphDatabase.driver(uri, auth=("neo4j", "change-this"))


@contextmanager
def _persistence_writer(driver: Driver | None = None) -> Generator[Neo4jPersistenceWriter]:
    if driver is not None:
        yield Neo4jPersistenceWriter(driver)
    else:
        with open_graph_driver() as owned_driver:
            owned_driver.verify_connectivity()
            yield Neo4jPersistenceWriter(owned_driver)
