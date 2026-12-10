"""Python entry points for ingestion, handoff persistence, context association, and reads."""

from __future__ import annotations

import os
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from migration_assistant.adapters.outbound.git.local_git import LocalGitAdapter
from migration_assistant.adapters.outbound.git.source_loader import load_sources
from migration_assistant.adapters.outbound.graphify import GraphifyAdapter
from migration_assistant.adapters.outbound.graphify_relationships import write_relationship_handoff
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.adapters.outbound.pipeline_storage import LocalPipelineStorage
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.application.graph_context import build_context_from_handoff_dir
from migration_assistant.application.pipeline import PipelineService
from migration_assistant.domain.pipeline import (
    HandoffImportError,
    PipelineResult,
    RelationshipHandoffResult,
)
from migration_assistant.domain.reference_source import ReferenceSourceConfig
from migration_assistant.domain.sources import LoadResult, SourceFile
from shared_contracts.records import GraphContext, SnapshotIdentity

__all__ = [
    "associate_snapshot_context",
    "ingest_step",
    "load_snapshot",
    "load_snapshot_context",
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
    with _persistence_writer() as writer:
        writer.persist_handoff(handoff)
        writer.persist_context(context)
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
    resolved_identity = snapshot_identity
    resolved_sources: list[Mapping[str, Any] | SourceFile] = list(sources)
    if handoff_dir is not None:
        identity_path = handoff_dir / "snapshot-identity.json"
        if resolved_identity is None and identity_path.is_file():
            resolved_identity = SnapshotIdentity.model_validate_json(
                identity_path.read_text(encoding="utf-8")
            )
        sources_path = handoff_dir / "sources.jsonl"
        if not resolved_sources and sources_path.is_file():
            import json

            resolved_sources = [
                json.loads(line)
                for line in sources_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        context_path = handoff_dir / "graph-context.json"
        if context_path.is_file():
            saved = GraphContext.model_validate_json(context_path.read_text(encoding="utf-8"))
            if project_id is None and saved.project is not None:
                project_id = saved.project.project_id
                project_name = project_name or saved.project.name
                project_source = project_source or saved.project.source
                project_public_url = project_public_url or saved.project.public_url
            if stage_id is None and saved.stage is not None:
                stage_id = saved.stage.stage_id
                ordinal = ordinal if ordinal is not None else saved.stage.ordinal
            if run_id is None:
                run_id = saved.run_id

    with _persistence_writer() as writer:
        return writer.associate_persisted_snapshot(
            snapshot_id,
            project_id=project_id,
            project_name=project_name,
            project_source=project_source,
            project_public_url=project_public_url,
            stage_id=stage_id,
            ordinal=ordinal,
            snapshot_identity=resolved_identity,
            sources=resolved_sources,
            run_id=run_id,
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
        )


def load_snapshot(snapshot_id: str) -> RelationshipHandoffResult:
    """Load entities and relationships; absent snapshots return empty dictionaries."""
    with _persistence_writer() as writer:
        entities = writer.load_entities(snapshot_id)
        relationships = writer.load_relationships(snapshot_id)
    return RelationshipHandoffResult(
        entity_count=len(entities),
        relationship_count=len(relationships),
        snapshot_id=snapshot_id,
        all_entities=entities,
        all_relationships=relationships,
    )


def load_snapshot_context(snapshot_id: str) -> dict[str, Any]:
    """Read the persisted project, stage, component, file, and evidence context."""
    with _persistence_writer() as writer:
        return writer.load_snapshot_context(snapshot_id)


@contextmanager
def _persistence_writer() -> Generator[Neo4jPersistenceWriter]:
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    with GraphDatabase.driver(uri, auth=("neo4j", "change-this")) as driver:
        driver.verify_connectivity()
        yield Neo4jPersistenceWriter(driver)
