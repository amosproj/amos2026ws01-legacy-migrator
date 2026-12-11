"""Unit tests for extended graph context, coverage, missing context, and Neo4j wiring."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from neo4j import Driver

from migration_assistant import api
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.application.graph_context import (
    build_context_from_handoff_dir,
    build_graph_context,
    evidence_id_for_locator,
    parse_git_locator,
)
from migration_assistant.application.pipeline import PipelineService
from migration_assistant.bootstrap import cli
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    GraphContext,
    RelationshipFact,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.snapshot_identity import compute_snapshot_identity
from shared_contracts.source_span import SourceSpan

CATALOG_HANDOFF_DIR = Path(__file__).parents[2] / "tests/fixtures/catalog-step-06-handoff"


def _sample_facts(snapshot_id: str, commit_sha: str) -> tuple[dict, dict]:
    span_a = SourceSpan(
        repo_id="catalog-service",
        path="src/CatalogResource.java",
        commit_sha=commit_sha,
        start_line=10,
        end_line=25,
    )
    sym = SymbolObservationFact(
        record_id=sha256(b"sym-1").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-class-1",
        kind="class",
        name="CatalogResource",
        qualified_name="com.ibm.CatalogResource",
        repo_id="catalog-service",
        source_span=span_a,
    )
    ext = ExternalSymbolObservationFact(
        record_id=sha256(b"ext-1").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-ext-1",
        name="List",
        qualified_name="java.util.List",
    )
    unresolved = UnresolvedSymbolObservationFact(
        record_id=sha256(b"unres-1").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-unres-1",
        kind="symbol",
        name="Override",
        qualified_name="Override",
        repo_id="catalog-service",
    )
    rel = RelationshipFact(
        record_id=sha256(b"rel-1").hexdigest(),
        snapshot_id=snapshot_id,
        relationship_type="REFERENCES",
        source_observation_id="obs-class-1",
        target_observation_id="obs-ext-1",
        evidence_ids=[
            evidence_id_for_locator(
                f"git:catalog-service@{commit_sha}:src/CatalogResource.java#L10-L25"
            )
        ],
        source_span=span_a,
    )
    entities = {f.record_id: f for f in (sym, ext, unresolved)}
    relationships = {rel.record_id: rel}
    return entities, relationships


def test_build_graph_context_separates_stage_and_analysis_identity_and_coverage() -> None:
    commit = "a" * 40
    identity = compute_snapshot_identity(
        {"catalog-service": commit},
        [{"name": "graphify", "version": "0.9.100"}],
        {"graphMode": "per-component"},
    )
    entities, relationships = _sample_facts(identity.snapshot_id, commit)
    sources = [
        {
            "repoId": "catalog-service",
            "origin": "target",
            "stage": "step-06",
            "commitSha": commit,
            "publicUrl": "https://example.test/org/catalog-service",
            "path": "src/CatalogResource.java",
            "language": "java",
            "sizeBytes": 120,
            "contentSha256": "b" * 64,
            "content": "\n".join(f"// line {i}" for i in range(1, 26)),
        },
        {
            "repoId": "catalog-service",
            "origin": "target",
            "stage": "step-06",
            "commitSha": commit,
            "publicUrl": "https://example.test/org/catalog-service",
            "path": "Dockerfile",
            "language": "dockerfile",
            "sizeBytes": 30,
            "contentSha256": "c" * 64,
            "content": "FROM openjdk:17\n",
        },
    ]

    context = build_graph_context(
        snapshot_id=identity.snapshot_id,
        entities=entities,
        relationships=relationships,
        run_id="run-001",
        snapshot_identity=identity,
        sources=sources,
        project_id="sunset-ref",
        project_name="Reference System",
        stage_id="step-06",
        ordinal=6,
        failed_sources={"catalog-service": ["Dockerfile"]},
        has_run_metadata=True,
    )

    assert context.snapshot_id == identity.snapshot_id
    assert context.analysis_id == identity.snapshot_id
    assert context.project is not None
    assert context.project.project_id == "sunset-ref"
    assert context.stage is not None
    assert context.stage.stage_id == "step-06"
    assert context.stage.step_id == "step-06"
    assert context.stage.ordinal == 6
    assert context.stage.stage_key == "sunset-ref:step-06"

    assert context.coverage.status == "partial"
    assert context.coverage.selected_file_count == 2
    assert context.coverage.covered_file_count == 1
    assert context.coverage.uncovered_file_count == 1
    assert context.coverage.uncovered_files == {"catalog-service": ["Dockerfile"]}
    assert context.coverage.failed_sources == {"catalog-service": ["Dockerfile"]}
    assert context.coverage.unresolved_symbol_count == 1

    files_by_path = {f.path: f for f in context.files}
    assert files_by_path["src/CatalogResource.java"].extraction_status == "extracted"
    assert files_by_path["src/CatalogResource.java"].symbol_count == 1
    assert files_by_path["Dockerfile"].extraction_status == "unextracted"
    assert files_by_path["Dockerfile"].symbol_count == 0

    comp = context.components[0]
    assert comp.origin == "target"
    assert comp.migration_role is None
    assert "migration_role" in comp.missing_context

    # JSON round-trip preserves camelCase contract
    restored = GraphContext.model_validate_json(context.model_dump_json(by_alias=True))
    assert restored == context


def test_missing_context_is_recorded_as_missing_never_guessed() -> None:
    commit = "d" * 40
    snapshot_id = "e" * 64
    entities, relationships = _sample_facts(snapshot_id, commit)

    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
    )

    assert context.project is None
    assert context.stage is None
    assert context.snapshot_identity is None
    assert context.coverage.status == "unknown"
    assert context.coverage.selected_file_count is None
    assert context.missing_context == [
        "extraction_run_metadata",
        "project",
        "snapshot_identity",
        "sources",
        "stage",
    ]
    assert context.components[0].origin is None
    assert context.components[0].migration_role is None
    assert context.components[0].missing_context == ["migration_role", "origin", "sources"]
    assert context.files[0].extraction_status == "observed_only"


def test_catalog_handoff_fixture_context_captures_partial_file_coverage() -> None:
    from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff

    handoff = read_relationship_handoff(CATALOG_HANDOFF_DIR)
    context = build_context_from_handoff_dir(CATALOG_HANDOFF_DIR, handoff)

    assert context.project is None
    assert "project" in context.missing_context
    assert context.stage is not None
    assert context.stage.stage_id == "step-06"
    assert context.coverage.selected_file_count == 10
    assert context.coverage.covered_file_count == 7
    assert context.coverage.uncovered_file_count == 3
    assert context.coverage.status == "partial"
    assert context.coverage.uncovered_files == {
        "legacy-example-catalog-service": [
            "Dockerfile",
            "src/main/resources/application.properties",
            "src/main/resources/import.sql",
        ]
    }
    assert len(context.evidences) > 0
    assert any(ev.kind == "commit" for ev in context.evidences)
    assert any(ev.kind == "source_span" for ev in context.evidences)


def test_parse_git_locator_handles_span_file_commit_and_unknown() -> None:
    sha = "a" * 40
    span_info = parse_git_locator(f"git:repo@{sha}:src/App.java#L3-L9")
    assert span_info == {
        "kind": "source_span",
        "repo_id": "repo",
        "commit_sha": sha,
        "path": "src/App.java",
        "start_line": 3,
        "end_line": 9,
    }
    assert parse_git_locator(f"git:repo@{sha}:Dockerfile") == {
        "kind": "source_file",
        "repo_id": "repo",
        "commit_sha": sha,
        "path": "Dockerfile",
    }
    assert parse_git_locator(f"git:repo@{sha}") == {
        "kind": "commit",
        "repo_id": "repo",
        "commit_sha": sha,
    }
    assert parse_git_locator("custom:opaque") is None


def test_pipeline_writes_graph_context_and_forwards_it_to_persistence(
    reference, pipeline_cli, tmp_path, persistence_writer
) -> None:
    from migration_assistant.adapters.outbound.git.local_git import LocalGitAdapter
    from migration_assistant.adapters.outbound.git.source_loader import load_sources
    from migration_assistant.adapters.outbound.graphify import GraphifyAdapter
    from migration_assistant.adapters.outbound.graphify_relationships import (
        write_relationship_handoff,
    )
    from migration_assistant.adapters.outbound.pipeline_storage import LocalPipelineStorage

    service = PipelineService(
        git_repo=LocalGitAdapter(),
        source_loader=load_sources,
        graph_builder=GraphifyAdapter(),
        handoff_writer=write_relationship_handoff,
        storage=LocalPipelineStorage(),
        persistence_writer=persistence_writer,
    )
    config = reference.config(project_id="test-proj", project_name="Test Project")
    result = service.run(config, tmp_path / "runs")

    context_file = result.run_directory / "graph-context.json"
    assert context_file.is_file()
    saved = GraphContext.model_validate_json(context_file.read_text(encoding="utf-8"))
    assert saved.project is not None
    assert saved.project.project_id == "test-proj"
    assert saved.stage is not None
    assert saved.stage.stage_id == "step-00"
    assert saved.run_id == result.run_directory.name

    persistence_writer.persist_handoff.assert_called_once()
    assert persistence_writer.persist_handoff.call_args.kwargs["context"] == saved


def test_associate_context_cli_and_api_wire_persisted_snapshot(monkeypatch, tmp_path) -> None:
    driver = MagicMock(spec_set=Driver)
    driver.__enter__.return_value = driver
    driver.__exit__.return_value = False
    writer = Mock(spec_set=Neo4jPersistenceWriter)
    expected = build_graph_context(
        snapshot_id="f" * 64,
        entities={},
        relationships={},
        project_id="proj-1",
        stage_id="step-06",
    )
    writer.associate_persisted_snapshot.return_value = expected
    monkeypatch.setattr(api.GraphDatabase, "driver", Mock(return_value=driver))
    monkeypatch.setattr(api, "Neo4jPersistenceWriter", Mock(return_value=writer))

    code = cli.run_context_association(
        [
            "--snapshot-id",
            "f" * 64,
            "--project-id",
            "proj-1",
            "--stage",
            "step-06",
        ]
    )
    assert code == 0
    writer.associate_persisted_snapshot.assert_called_once()
    assert writer.associate_persisted_snapshot.call_args.args == ("f" * 64,)
    assert writer.associate_persisted_snapshot.call_args.kwargs["project_id"] == "proj-1"
    assert writer.associate_persisted_snapshot.call_args.kwargs["stage_id"] == "step-06"


def test_associate_persisted_snapshot_raises_when_snapshot_absent_in_neo4j() -> None:
    driver = MagicMock(spec_set=Driver)
    driver.execute_query.side_effect = [
        ([], None, None),
        ([], None, None),
        ([{"snapshot": None, "project": None, "stage": None}], None, None),
    ]
    writer = Neo4jPersistenceWriter(driver)

    with pytest.raises(ValueError, match="has no persisted observations"):
        writer.associate_persisted_snapshot("missing-snapshot")


def test_mock_driver_persist_context_executes_idempotent_merges() -> None:
    executed_queries: list[str] = []
    tx = MagicMock()

    def run_cypher(query, **kwargs):
        executed_queries.append(query)
        return SimpleNamespace(consume=lambda: None)

    tx.run.side_effect = run_cypher
    session = MagicMock()
    session.__enter__.return_value = session
    session.__exit__.return_value = False
    session.execute_write.side_effect = lambda fn, *args: fn(tx, *args)

    driver = MagicMock(spec_set=Driver)
    driver.session.return_value = session

    commit = "a" * 40
    snapshot_id = "b" * 64
    entities, relationships = _sample_facts(snapshot_id, commit)
    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
        project_id="proj-x",
        stage_id="step-06",
    )
    Neo4jPersistenceWriter(driver).persist_context(context)

    joined = "\n".join(executed_queries)
    assert "MERGE (n:Project { project_id: $k_project_id })" in joined
    assert "MERGE (n:Stage { stage_key: $k_stage_key })" in joined
    assert "MERGE (n:Snapshot { snapshot_id: $k_snapshot_id })" in joined
    assert "MERGE (n:ComponentState" in joined
    assert "MERGE (n:CodeGraph" in joined
    assert "MERGE (n:File" in joined
    assert "MERGE (n:Evidence" in joined
    assert "MERGE (f)-[:DECLARES" in joined
    assert "MERGE (s)-[:SCOPES" in joined
    assert "MERGE (src)-[r:EVIDENCES" in joined


def test_neo4j_graph_store_rejects_unsafe_identifiers() -> None:
    from migration_assistant.adapters.outbound.neo4j_store import (
        Neo4jGraphStore,
        NodeModel,
        UniqueConstraint,
    )

    with pytest.raises(ValueError, match="Unsafe Neo4j"):
        UniqueConstraint("bad name", "Project", ("project_id",)).to_cypher()

    tx = MagicMock()
    with pytest.raises(ValueError, match="Unsafe Neo4j"):
        Neo4jGraphStore.merge_node(
            tx,
            NodeModel("Project`DROP", ("project_id",)),
            key_values={"project_id": "x"},
            props={"project_id": "x"},
        )
