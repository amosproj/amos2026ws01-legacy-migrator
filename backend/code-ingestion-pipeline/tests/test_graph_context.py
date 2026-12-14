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
    executed: list[tuple[str, dict]] = []
    tx = MagicMock()

    def run_cypher(query, **kwargs):
        executed.append((query, kwargs))
        return SimpleNamespace(consume=lambda: None)

    tx.run.side_effect = run_cypher
    session = MagicMock()
    session.__enter__.return_value = session
    session.__exit__.return_value = False
    session.execute_write.side_effect = lambda fn, *args, **kwargs: fn(tx, *args, **kwargs)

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
        umbrella_ref="refs/tags/step-06",
        umbrella_commit_sha="c" * 40,
    )
    Neo4jPersistenceWriter(driver).persist_context(context)

    joined = "\n".join(query for query, _ in executed)
    assert "MERGE (n:Project { project_id: $k_project_id })" in joined
    assert "MERGE (n:Stage { stage_key: $k_stage_key })" in joined
    assert "MERGE (n:Snapshot { snapshot_id: $k_snapshot_id }) SET n += $props" in joined
    assert (
        "MERGE (n:ComponentState { snapshot_id: $f_snapshot_id, repo_id: row.repo_id }) "
        "SET n += row.state_props" in joined
    )
    assert (
        "MERGE (n:CodeGraph { snapshot_id: $f_snapshot_id, repo_id: row.repo_id }) "
        "SET n += row.props" in joined
    )
    assert (
        "MERGE (n:File { snapshot_id: $f_snapshot_id, file_id: row.file_id }) "
        "SET n += row.props" in joined
    )
    assert "MERGE (n:Evidence" in joined
    assert "MERGE (src)-[r:DECLARES" in joined
    assert "MERGE (s)-[:SCOPES" in joined
    assert "MERGE (src)-[r:EVIDENCES" in joined

    stage_call = next(kw for q, kw in executed if "MERGE (n:Stage" in q)
    assert stage_call["props"]["umbrella_ref"] == "refs/tags/step-06"
    assert stage_call["props"]["umbrella_commit_sha"] == "c" * 40
    snap_call = next(kw for q, kw in executed if "MERGE (n:Snapshot" in q)
    assert "stage_id" not in snap_call["props"]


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


def test_shared_relationship_evidence_ids_and_windows_unresolved_paths() -> None:
    commit = "a" * 40
    snapshot_id = "b" * 64
    span_a = SourceSpan(
        repo_id="repo-a",
        path="src/Service.java",
        commit_sha=commit,
        start_line=1,
        end_line=10,
    )
    shared_ev_id = evidence_id_for_locator(f"git:repo-a@{commit}:src/Service.java#L1-L10")
    sym = SymbolObservationFact(
        record_id=sha256(b"sym-shared").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-sym-1",
        kind="class",
        name="Service",
        qualified_name="demo.Service",
        repo_id="repo-a",
        source_span=span_a,
    )
    unresolved = UnresolvedSymbolObservationFact(
        record_id=sha256(b"unres-win").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-win-1",
        kind="method",
        name="helper",
        qualified_name="demo.Service.helper",
        repo_id="repo-a",
        source_file=r"src\Service.java",
    )
    ext = ExternalSymbolObservationFact(
        record_id=sha256(b"ext-shared").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-ext-1",
        name="List",
        qualified_name="java.util.List",
    )
    rel1 = RelationshipFact(
        record_id=sha256(b"rel-shared-1").hexdigest(),
        snapshot_id=snapshot_id,
        relationship_type="CALLS",
        source_observation_id="obs-sym-1",
        target_observation_id="obs-ext-1",
        evidence_ids=[shared_ev_id, "custom-ev-1"],
    )
    rel2 = RelationshipFact(
        record_id=sha256(b"rel-shared-2").hexdigest(),
        snapshot_id=snapshot_id,
        relationship_type="REFERENCES",
        source_observation_id="obs-win-1",
        target_observation_id="obs-ext-1",
        evidence_ids=[shared_ev_id, "custom-ev-1"],
    )
    entities = {f.record_id: f for f in (sym, unresolved, ext)}
    relationships = {r.record_id: r for r in (rel1, rel2)}
    sources = [
        {
            "repoId": "repo-a",
            "path": "src/Service.java",
            "commitSha": commit,
            "language": "java",
        }
    ]

    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
        sources=sources,
    )
    file_ctx = context.files[0]
    assert file_ctx.declared_observation_ids == ["obs-sym-1", "obs-win-1"]
    assert file_ctx.symbol_count == 2

    ev_by_id = {ev.evidence_id: ev for ev in context.evidences}
    assert ev_by_id[shared_ev_id].kind == "source_span"
    assert ev_by_id[shared_ev_id].relationship_record_ids == sorted(
        [rel1.record_id, rel2.record_id]
    )
    assert ev_by_id[shared_ev_id].relationship_source_observation_ids == ["obs-sym-1", "obs-win-1"]
    assert ev_by_id["custom-ev-1"].relationship_record_ids == sorted(
        [rel1.record_id, rel2.record_id]
    )
    assert ev_by_id["custom-ev-1"].relationship_source_observation_ids == ["obs-sym-1", "obs-win-1"]


def test_partial_component_coverage_and_deduplicated_counts() -> None:
    commit = "a" * 40
    snapshot_id = "b" * 64
    span_a = SourceSpan(
        repo_id="repo-a",
        path="src/A.java",
        commit_sha=commit,
        start_line=1,
        end_line=5,
    )
    span_b = SourceSpan(
        repo_id="repo-b",
        path="src/B.java",
        commit_sha=commit,
        start_line=1,
        end_line=5,
    )
    sym_a = SymbolObservationFact(
        record_id=sha256(b"sym-a").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-a",
        kind="class",
        name="A",
        qualified_name="A",
        repo_id="repo-a",
        source_span=span_a,
    )
    sym_b = SymbolObservationFact(
        record_id=sha256(b"sym-b").hexdigest(),
        snapshot_id=snapshot_id,
        observation_id="obs-b",
        kind="class",
        name="B",
        qualified_name="B",
        repo_id="repo-b",
        source_span=span_b,
    )
    # Only repo-a has sources; repo-b is observed_only ("unknown" coverage).
    # Duplicate row for repo-a should not inflate selected_file_count.
    sources = [
        {"repoId": "repo-a", "path": "src/A.java", "commitSha": commit, "language": "java"},
        {"repoId": "repo-a", "path": "src/A.java", "commitSha": commit, "language": "java"},
    ]
    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities={sym_a.record_id: sym_a, sym_b.record_id: sym_b},
        relationships={},
        sources=sources,
    )
    comp_map = {comp.repo_id: comp for comp in context.components}
    assert comp_map["repo-a"].coverage_status == "complete"
    assert comp_map["repo-b"].coverage_status == "unknown"
    assert context.coverage.selected_file_count == 1
    assert context.coverage.status == "partial"


def test_build_context_from_handoff_dir_preserves_saved_metadata_and_guards_overrides(
    tmp_path,
) -> None:
    from migration_assistant.domain.pipeline import RelationshipHandoffResult

    commit = "a" * 40
    identity = compute_snapshot_identity(
        {"repo-a": commit}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    entities, _ = _sample_facts(identity.snapshot_id, commit)
    # Remove unresolved so only skipped_file_count keeps saved context "partial".
    clean_entities = {
        k: v for k, v in entities.items() if not isinstance(v, UnresolvedSymbolObservationFact)
    }
    assert len(clean_entities) == 2

    saved_sources = [
        {
            "repoId": "repo-a",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit,
            "publicUrl": "https://example.test/org/repo-a",
            "path": "src/CatalogResource.java",
            "language": "java",
        }
    ]
    span_a = SourceSpan(
        repo_id="repo-a",
        path="src/CatalogResource.java",
        commit_sha=commit,
        start_line=1,
        end_line=5,
    )
    sym_a = SymbolObservationFact(
        record_id=sha256(b"sym-dir").hexdigest(),
        snapshot_id=identity.snapshot_id,
        observation_id="obs-dir-1",
        kind="class",
        name="CatalogResource",
        qualified_name="com.ibm.CatalogResource",
        repo_id="repo-a",
        source_span=span_a,
    )
    saved = build_graph_context(
        snapshot_id=identity.snapshot_id,
        entities={sym_a.record_id: sym_a},
        relationships={},
        run_id="run-saved-1",
        snapshot_identity=identity,
        sources=saved_sources,
        project_id="proj-old",
        project_name="Old Project Name",
        stage_id="step-05",
        ordinal=5,
        umbrella_ref="refs/tags/step-05",
        umbrella_commit_sha="c" * 40,
        ref_overrides={"repo-a": "refs/tags/repo-a-step-05"},
        migration_role_overrides={"repo-a": "transition"},
        skipped_file_count=2,
        skipped_by_reason={"too_large": 2},
        loaded_by_language={"java": 1},
        has_run_metadata=True,
    )
    assert saved.coverage.status == "partial"
    assert saved.coverage.skipped_file_count == 2

    (tmp_path / "graph-context.json").write_text(
        saved.model_dump_json(by_alias=True), encoding="utf-8"
    )
    (tmp_path / "snapshot-identity.json").write_text(
        identity.model_dump_json(by_alias=True), encoding="utf-8"
    )
    import json

    (tmp_path / "sources.jsonl").write_text(json.dumps(saved_sources[0]) + "\n", encoding="utf-8")
    handoff = RelationshipHandoffResult(
        entity_count=1,
        relationship_count=0,
        snapshot_id=identity.snapshot_id,
        all_entities={sym_a.record_id: sym_a},
        all_relationships={},
    )

    rebuilt = build_context_from_handoff_dir(tmp_path, handoff)
    assert rebuilt.stage is not None
    assert rebuilt.stage.umbrella_ref == "refs/tags/step-05"
    assert rebuilt.stage.umbrella_commit_sha == "c" * 40
    assert rebuilt.components[0].ref == "refs/tags/repo-a-step-05"
    assert rebuilt.components[0].migration_role == "transition"
    assert rebuilt.coverage.skipped_file_count == 2
    assert rebuilt.coverage.skipped_by_reason == {"too_large": 2}
    assert rebuilt.coverage.status == "partial"

    # Overriding project_id / stage_id must not copy old project_name / ordinal.
    reassigned = build_context_from_handoff_dir(
        tmp_path, handoff, project_id="proj-new", stage_id="step-06"
    )
    assert reassigned.project is not None
    assert reassigned.project.project_id == "proj-new"
    assert reassigned.project.name is None
    assert reassigned.stage is not None
    assert reassigned.stage.stage_id == "step-06"
    assert reassigned.stage.ordinal is None
    assert reassigned.stage.umbrella_commit_sha is None


def test_associate_persisted_snapshot_without_sources_preserves_metadata_and_cleans_unassigned(
    monkeypatch,
) -> None:
    commit = "a" * 40
    identity = compute_snapshot_identity(
        {"repo-a": commit}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    span_a = SourceSpan(
        repo_id="repo-a",
        path="src/Service.java",
        commit_sha=commit,
        start_line=1,
        end_line=8,
    )
    sym = SymbolObservationFact(
        record_id=sha256(b"sym-backfill").hexdigest(),
        snapshot_id=identity.snapshot_id,
        observation_id="obs-backfill-1",
        kind="class",
        name="Service",
        qualified_name="demo.Service",
        repo_id="repo-a",
        source_span=span_a,
    )
    existing_ctx = {
        "snapshot": {
            "snapshot_id": identity.snapshot_id,
            "coverage_status": "partial",
            "missing_context": ["project"],
            "snapshot_identity_json": identity.model_dump_json(by_alias=True),
        },
        "project": None,
        "stages": [
            {
                "stage_key": "unassigned:step-05",
                "stage_id": "step-05",
                "step_id": "step-05",
                "ordinal": 5,
                "umbrella_ref": "refs/tags/step-05",
                "umbrella_commit_sha": "c" * 40,
            }
        ],
        "extraction_runs": [
            {
                "run_id": "run-1",
                "status": "partial",
                "skipped_file_count": 1,
                "skipped_by_reason_json": '{"too_large": 1}',
                "loaded_by_language_json": '{"java": 1}',
                "missing_context": ["project"],
            }
        ],
        "components": [
            {
                "component": {"repo_id": "repo-a", "public_url": "https://example.test/repo-a"},
                "component_state": {
                    "repo_id": "repo-a",
                    "commit_sha": commit,
                    "origin": "legacy",
                    "migration_role": "legacy",
                    "ref": "refs/tags/step-05",
                    "public_url": "https://example.test/repo-a",
                },
                "commit": {"repo_id": "repo-a", "commit_sha": commit, "ref": "refs/tags/step-05"},
                "code_graph": {"repo_id": "repo-a"},
                "files": [
                    {
                        "file_id": "f-1",
                        "repo_id": "repo-a",
                        "path": "src/Service.java",
                        "commit_sha": commit,
                        "language": "java",
                        "size_bytes": 120,
                        "content_sha256": "d" * 64,
                        "extraction_status": "extracted",
                        "span_repo_id": "repo-a",
                        "span_path": "src/Service.java",
                        "span_commit_sha": commit,
                        "span_start_line": 1,
                        "span_end_line": 8,
                    }
                ],
            }
        ],
        "evidences": [],
        "counts": {"scoped": 1, "members": 1, "declared": 1, "evidence_links": 0},
    }

    executed: list[tuple[str, dict]] = []
    tx = MagicMock()

    def run_cypher(query, **kwargs):
        executed.append((query, kwargs))
        return SimpleNamespace(consume=lambda: None)

    tx.run.side_effect = run_cypher
    session = MagicMock()
    session.__enter__.return_value = session
    session.__exit__.return_value = False
    session.execute_write.side_effect = lambda fn, *args, **kwargs: fn(tx, *args, **kwargs)
    driver = MagicMock(spec_set=Driver)
    driver.session.return_value = session

    writer = Neo4jPersistenceWriter(driver)
    monkeypatch.setattr(writer, "load_entities", Mock(return_value={sym.record_id: sym}))
    monkeypatch.setattr(writer, "load_relationships", Mock(return_value={}))
    monkeypatch.setattr(writer, "load_snapshot_context", Mock(return_value=existing_ctx))

    result = writer.associate_persisted_snapshot(
        identity.snapshot_id, project_id="proj-real", project_name="Real Project"
    )
    assert result.project is not None
    assert result.project.project_id == "proj-real"
    assert result.stage is not None
    assert result.stage.stage_key == "proj-real:step-05"
    assert result.stage.umbrella_commit_sha == "c" * 40
    assert result.components[0].origin == "legacy"
    assert result.components[0].migration_role == "legacy"
    assert result.files[0].language == "java"
    assert result.files[0].size_bytes == 120
    assert result.files[0].extraction_status == "extracted"
    assert result.coverage.status == "partial"
    assert result.coverage.skipped_file_count == 1
    assert "sources" not in result.missing_context

    joined = "\n".join(q for q, _ in executed)
    assert "DELETE r WITH st WHERE NOT (st)-[:SELECTS_SNAPSHOT]->()" in joined
    cleanup_call = next(kw for q, kw in executed if "DELETE r WITH st" in q)
    assert cleanup_call["unassigned_prefix"] == "unassigned:"
    assert any(
        "WHERE p.project_id <> $project_id DELETE r" in q and kw.get("project_id") == "proj-real"
        for q, kw in executed
    )
    run_call = next(kw for q, kw in executed if "MERGE (n:ExtractionRun" in q)
    assert run_call["props"]["status"] == "reconciled"


def test_associate_context_cli_reports_clear_errors(monkeypatch, tmp_path, capsys) -> None:
    driver = MagicMock(spec_set=Driver)
    driver.__enter__.return_value = driver
    driver.__exit__.return_value = False
    driver.execute_query.side_effect = [
        ([], None, None),
        ([], None, None),
        ([{"snapshot": None, "project": None, "stage": None}], None, None),
    ]
    driver_factory = Mock(return_value=driver)
    monkeypatch.setattr(api.GraphDatabase, "driver", driver_factory)

    # 1. Missing snapshot in Neo4j -> exit code 1 with clear error message
    code = cli.run_context_association(["--snapshot-id", "missing-snapshot"])
    assert code == 1
    assert "has no persisted observations" in capsys.readouterr().err

    # 2. Non-existent --handoff-dir -> exit code 1 without connecting to Neo4j
    driver_factory.reset_mock()
    code = cli.run_context_association(
        ["--snapshot-id", "snap-a", "--handoff-dir", str(tmp_path / "does-not-exist")]
    )
    assert code == 1
    driver_factory.assert_not_called()
    assert "Handoff directory does not exist" in capsys.readouterr().err

    # 3. Mismatched --handoff-dir snapshot ID -> exit code 1 without connecting to Neo4j
    other_identity = compute_snapshot_identity(
        {"repo": "a" * 40}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    mismatch_dir = tmp_path / "other-run"
    mismatch_dir.mkdir()
    (mismatch_dir / "snapshot-identity.json").write_text(
        other_identity.model_dump_json(by_alias=True), encoding="utf-8"
    )
    code = cli.run_context_association(
        ["--snapshot-id", "snap-a", "--handoff-dir", str(mismatch_dir)]
    )
    assert code == 1
    driver_factory.assert_not_called()
    assert "does not match expected snapshot snap-a" in capsys.readouterr().err

    # 4. Blank --project-id / --stage -> exit code 1
    assert cli.run_context_association(["--snapshot-id", "snap-a", "--project-id", "   "]) == 1
    assert "must not be empty" in capsys.readouterr().err
    assert cli.run_context_association(["--snapshot-id", "snap-a", "--stage", ""]) == 1
    assert "must not be empty" in capsys.readouterr().err


def test_neo4j_store_hardening_and_edge_props_field() -> None:
    from migration_assistant.adapters.outbound.neo4j_store import (
        EdgeModel,
        Neo4jGraphStore,
        NodeModel,
    )

    tx = MagicMock()
    node_a = NodeModel("ComponentState", ("snapshot_id", "repo_id"))
    node_b = NodeModel("DeploymentNode", ("snapshot_id", "name"))
    edge = EdgeModel("HOSTS", node_b, node_a, ("snapshot_id",))

    with pytest.raises(ValueError, match="requires at least one filter"):
        Neo4jGraphStore.delete_nodes(tx, node_a, where={})

    queries: list[tuple[str, dict]] = []
    tx.run.side_effect = lambda q, **kw: (
        queries.append((q, kw)) or SimpleNamespace(consume=lambda: None)
    )
    Neo4jGraphStore.merge_edges(
        tx,
        edge,
        [{"node": "api", "repo_id": "svc", "props": {"port": 8080}}],
        fixed_source={"snapshot_id": "s1"},
        fixed_target={"snapshot_id": "s1"},
        fixed_edge={"snapshot_id": "s1"},
        source_field_map={"name": "node"},
        props_field="props",
    )
    assert len(queries) == 1
    query, _ = queries[0]
    assert "SET r += row.props" in query
    assert "name: row.node" in query


def test_context_models_reject_blank_ids_and_fallbacks_do_not_override_sources() -> None:
    from shared_contracts.records import ProjectContext, StageContext

    with pytest.raises(ValueError, match="must not be empty"):
        ProjectContext(project_id="   ")
    with pytest.raises(ValueError, match="must not be empty"):
        StageContext(stage_key="   ", stage_id="step-05", step_id="step-05")

    trimmed = ProjectContext(project_id="  proj-1  ", name="   ")
    assert trimmed.project_id == "proj-1"
    assert trimmed.name is None

    commit = "a" * 40
    snapshot_id = "b" * 64
    entities, relationships = _sample_facts(snapshot_id, commit)
    sources = [
        {"repoId": "catalog-service", "path": "src/CatalogResource.java", "origin": "target"}
    ]
    ctx = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
        sources=sources,
        origin_fallbacks={"catalog-service": "legacy"},
        migration_role_fallbacks={"catalog-service": "legacy"},
    )
    assert ctx.components[0].origin == "target"
    assert ctx.components[0].migration_role == "legacy"


def test_neo4j_store_and_context_merge_defaults_are_additive() -> None:
    from migration_assistant.adapters.outbound.neo4j_context import (
        merge_context_tx,
        prepare_context_payload,
    )
    from migration_assistant.adapters.outbound.neo4j_store import (
        EdgeModel,
        Neo4jGraphStore,
        NodeModel,
    )

    tx = MagicMock()
    queries: list[tuple[str, dict]] = []
    tx.run.side_effect = lambda q, **kw: (
        queries.append((q, kw)) or SimpleNamespace(consume=lambda: None)
    )

    comp_state = NodeModel("ComponentState", ("snapshot_id", "repo_id"))
    file_model = NodeModel("File", ("snapshot_id", "file_id"))
    edge_model = EdgeModel("HAS_FILE", comp_state, file_model, ("snapshot_id",))

    # merge_node defaults to += and only uses = when replace_props=True
    Neo4jGraphStore.merge_node(
        tx,
        comp_state,
        key_values={"snapshot_id": "s1", "repo_id": "svc"},
        props={"exposed_port": 8080},
    )
    assert "SET n += $props" in queries[-1][0]

    Neo4jGraphStore.merge_node(
        tx,
        comp_state,
        key_values={"snapshot_id": "s1", "repo_id": "svc"},
        props={"snapshot_id": "s1", "repo_id": "svc", "origin": "target"},
        replace_props=True,
    )
    assert "SET n = $props" in queries[-1][0]

    # merge_nodes defaults to += and only uses = when replace_props=True
    Neo4jGraphStore.merge_nodes(
        tx,
        file_model,
        [{"file_id": "f1", "extra_props": {"http_route_count": 2}}],
        fixed_keys={"snapshot_id": "s1"},
        props_field="extra_props",
    )
    assert "SET n += row.extra_props" in queries[-1][0]

    Neo4jGraphStore.merge_nodes(
        tx,
        file_model,
        [{"file_id": "f1", "props": {"snapshot_id": "s1", "file_id": "f1"}}],
        fixed_keys={"snapshot_id": "s1"},
        replace_props=True,
    )
    assert "SET n = row.props" in queries[-1][0]

    # merge_edge defaults to += and only uses = when replace_props=True
    Neo4jGraphStore.merge_edge(
        tx,
        edge_model,
        source_values={"snapshot_id": "s1", "repo_id": "svc"},
        target_values={"snapshot_id": "s1", "file_id": "f1"},
        edge_values={"snapshot_id": "s1"},
        props={"role": "config"},
    )
    assert "SET r += $props" in queries[-1][0]

    Neo4jGraphStore.merge_edge(
        tx,
        edge_model,
        source_values={"snapshot_id": "s1", "repo_id": "svc"},
        target_values={"snapshot_id": "s1", "file_id": "f1"},
        edge_values={"snapshot_id": "s1"},
        props={"snapshot_id": "s1", "role": "config"},
        replace_props=True,
    )
    assert "SET r = $props" in queries[-1][0]

    # merge_context_tx defaults to additive (+=) for all node merges
    commit = "a" * 40
    snapshot_id = "b" * 64
    entities, relationships = _sample_facts(snapshot_id, commit)
    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
        run_id="run-default-additive",
        project_id="proj-1",
        stage_id="step-06",
        sources=[
            {
                "repoId": "catalog-service",
                "path": "src/CatalogResource.java",
                "commitSha": commit,
                "origin": "target",
            }
        ],
    )
    payload = prepare_context_payload(context)

    queries.clear()
    merge_context_tx(tx, payload)
    node_queries_default = [q for q, _ in queries if "MERGE (n:" in q]
    assert node_queries_default
    assert all("SET n +=" in q for q in node_queries_default)
    assert not any("SET n =" in q for q in node_queries_default)

    # Explicit replace_props=True replaces snapshot-scoped nodes while keeping shared nodes additive
    queries.clear()
    merge_context_tx(tx, payload, replace_props=True)
    replaced_labels = {
        q.split("MERGE (n:", 1)[1].split()[0]
        for q, _ in queries
        if "MERGE (n:" in q and "SET n =" in q
    }
    additive_labels = {
        q.split("MERGE (n:", 1)[1].split()[0]
        for q, _ in queries
        if "MERGE (n:" in q and "SET n +=" in q
    }
    assert replaced_labels == {"Snapshot", "ExtractionRun", "ComponentState", "CodeGraph", "File"}
    assert additive_labels == {"Project", "Stage", "Component", "Commit", "Evidence"}


def test_minimal_handoff_dir_preserves_neo4j_run_diagnostics_on_association(
    monkeypatch, tmp_path
) -> None:
    import json

    from migration_assistant.application.graph_context import load_handoff_context_inputs
    from migration_assistant.domain.pipeline import RelationshipHandoffResult

    commit = "a" * 40
    identity = compute_snapshot_identity(
        {"repo-a": commit}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    span_a = SourceSpan(
        repo_id="repo-a",
        path="src/Service.java",
        commit_sha=commit,
        start_line=1,
        end_line=8,
    )
    sym = SymbolObservationFact(
        record_id=sha256(b"sym-legacy-handoff").hexdigest(),
        snapshot_id=identity.snapshot_id,
        observation_id="obs-legacy-1",
        kind="class",
        name="Service",
        qualified_name="demo.Service",
        repo_id="repo-a",
        source_span=span_a,
    )
    sources = [
        {
            "repoId": "repo-a",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit,
            "path": "src/Service.java",
            "language": "java",
        }
    ]

    # Legacy/minimal handoff folder without graph-context.json, graphs/, or relationship-issues
    legacy_dir = tmp_path / "legacy-run"
    legacy_dir.mkdir()
    (legacy_dir / "snapshot-identity.json").write_text(
        identity.model_dump_json(by_alias=True), encoding="utf-8"
    )
    (legacy_dir / "sources.jsonl").write_text(json.dumps(sources[0]) + "\n", encoding="utf-8")

    inputs = load_handoff_context_inputs(legacy_dir, expected_snapshot_id=identity.snapshot_id)
    assert inputs.failed_sources is None
    assert inputs.relationship_issue_count is None
    assert inputs.handoff_issue_count is None
    assert inputs.skipped_file_count is None
    assert inputs.skipped_by_reason is None
    assert inputs.loaded_by_language is None
    assert inputs.has_run_metadata is None

    # Standalone context construction applies 0 / {} / False defaults
    handoff = RelationshipHandoffResult(
        entity_count=1,
        relationship_count=0,
        snapshot_id=identity.snapshot_id,
        all_entities={sym.record_id: sym},
        all_relationships={},
    )
    standalone_ctx = build_context_from_handoff_dir(legacy_dir, handoff)
    assert standalone_ctx.coverage.failed_sources == {}
    assert standalone_ctx.coverage.relationship_issue_count == 0
    assert standalone_ctx.coverage.handoff_issue_count == 0
    assert standalone_ctx.coverage.skipped_by_reason == {}
    assert "extraction_run_metadata" in standalone_ctx.missing_context

    # Association against persisted Neo4j state preserves existing run diagnostics & partial status
    existing_ctx = {
        "snapshot": {
            "snapshot_id": identity.snapshot_id,
            "coverage_status": "partial",
            "missing_context": ["project"],
            "snapshot_identity_json": identity.model_dump_json(by_alias=True),
        },
        "project": None,
        "stages": [],
        "extraction_runs": [
            {
                "run_id": "run-orig",
                "status": "partial",
                "failed_sources_json": '{"repo-a": ["src/Broken.java"]}',
                "relationship_issue_count": 3,
                "handoff_issue_count": 1,
                "skipped_file_count": 2,
                "skipped_by_reason_json": '{"too_large": 2}',
                "loaded_by_language_json": '{"java": 1}',
                "missing_context": ["project"],
            }
        ],
        "components": [],
        "evidences": [],
        "counts": {"scoped": 1, "members": 1, "declared": 1, "evidence_links": 0},
    }

    tx = MagicMock()
    tx.run.return_value = SimpleNamespace(consume=lambda: None)
    session = MagicMock()
    session.__enter__.return_value = session
    session.__exit__.return_value = False
    session.execute_write.side_effect = lambda fn, *args, **kwargs: fn(tx, *args, **kwargs)
    driver = MagicMock(spec_set=Driver)
    driver.__enter__.return_value = driver
    driver.__exit__.return_value = False
    driver.session.return_value = session

    writer = Neo4jPersistenceWriter(driver)
    monkeypatch.setattr(writer, "load_entities", Mock(return_value={sym.record_id: sym}))
    monkeypatch.setattr(writer, "load_relationships", Mock(return_value={}))
    monkeypatch.setattr(writer, "load_snapshot_context", Mock(return_value=existing_ctx))
    monkeypatch.setattr(api.GraphDatabase, "driver", Mock(return_value=driver))
    monkeypatch.setattr(api, "Neo4jPersistenceWriter", Mock(return_value=writer))

    associated = api.associate_snapshot_context(
        identity.snapshot_id,
        handoff_dir=legacy_dir,
        project_id="proj-preserved",
    )
    assert associated.project is not None
    assert associated.project.project_id == "proj-preserved"
    assert "extraction_run_metadata" not in associated.missing_context
    assert associated.coverage.failed_sources == {"repo-a": ["src/Broken.java"]}
    assert associated.coverage.relationship_issue_count == 3
    assert associated.coverage.handoff_issue_count == 1
    assert associated.coverage.skipped_file_count == 2
    assert associated.coverage.skipped_by_reason == {"too_large": 2}
    assert associated.coverage.status == "partial"


def test_load_handoff_context_inputs_rejects_unrelated_dir_and_mismatched_code_graphs(
    monkeypatch, tmp_path, capsys
) -> None:
    from migration_assistant.application.graph_context import load_handoff_context_inputs
    from shared_contracts.records import CodeGraphFact

    driver_factory = Mock()
    monkeypatch.setattr(api.GraphDatabase, "driver", driver_factory)

    # 1. Existing empty directory raises ValueError
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="does not contain any known handoff files"):
        load_handoff_context_inputs(empty_dir, expected_snapshot_id="snap-a")

    # 2. Existing unrelated directory raises ValueError and CLI exits 1 without connecting
    unrelated_dir = tmp_path / "unrelated"
    unrelated_dir.mkdir()
    (unrelated_dir / "README.md").write_text("unrelated", encoding="utf-8")
    code = cli.run_context_association(
        ["--snapshot-id", "snap-a", "--handoff-dir", str(unrelated_dir)]
    )
    assert code == 1
    driver_factory.assert_not_called()
    assert "does not contain any known handoff files" in capsys.readouterr().err

    # 3. code-graphs.jsonl with mismatched snapshot_id raises ValueError even if identity matches
    commit = "a" * 40
    identity = compute_snapshot_identity(
        {"repo-a": commit}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    cg_mismatch_dir = tmp_path / "cg-mismatch"
    cg_mismatch_dir.mkdir()
    (cg_mismatch_dir / "snapshot-identity.json").write_text(
        identity.model_dump_json(by_alias=True), encoding="utf-8"
    )
    foreign_cg = CodeGraphFact(
        record_type="CodeGraph",
        record_id=sha256(b"foreign-cg").hexdigest(),
        snapshot_id="f" * 64,
        repo_id="repo-a",
        commit_sha=commit,
    )
    (cg_mismatch_dir / "code-graphs.jsonl").write_text(
        foreign_cg.to_jsonl() + "\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="code-graphs snapshot"):
        load_handoff_context_inputs(cg_mismatch_dir, expected_snapshot_id=identity.snapshot_id)

    code = cli.run_context_association(
        [
            "--snapshot-id",
            identity.snapshot_id,
            "--handoff-dir",
            str(cg_mismatch_dir),
        ]
    )
    assert code == 1
    driver_factory.assert_not_called()
    assert "code-graphs snapshot" in capsys.readouterr().err
