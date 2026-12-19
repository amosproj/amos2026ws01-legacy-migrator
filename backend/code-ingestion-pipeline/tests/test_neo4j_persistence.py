"""Real Neo4j round trips; use a disposable database, never the demo volume.

Start an isolated server from the repository root:
    sudo docker run --rm -d --name amos-neo4j-persistence-test \
        -p 127.0.0.1:17687:7687 -e NEO4J_AUTH=neo4j/test-only-password neo4j:2026.10.2

Run from backend/code-ingestion-pipeline/:
    NEO4J_TEST_URI=bolt://localhost:17687 uv run --locked --project .. pytest \
        tests/test_neo4j_persistence.py -q
"""

import json
import os
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

import pytest
from neo4j import GraphDatabase
from neo4j.exceptions import ConstraintError

from migration_assistant.adapters.outbound.database_access import extract_database_access
from migration_assistant.adapters.outbound.graphify_relationships import write_jsonl_records
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipFact,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.snapshot_identity import compute_snapshot_identity
from shared_contracts.source_span import SourceSpan

pytestmark = pytest.mark.skipif(
    not os.environ.get("NEO4J_TEST_URI"),
    reason="set NEO4J_TEST_URI to a disposable Neo4j server to run integration tests",
)


@pytest.fixture
def database():
    snapshot = f"neo4j-persistence-test-{uuid4().hex}"
    with GraphDatabase.driver(
        os.environ["NEO4J_TEST_URI"], auth=("neo4j", "test-only-password")
    ) as driver:
        driver.verify_connectivity()
        try:
            yield driver, snapshot
        finally:
            snapshots = [snapshot, f"{snapshot}-other"]
            driver.execute_query(
                "MATCH (s:Snapshot) WHERE s.snapshot_id IN $snapshots "
                "OPTIONAL MATCH (s)-[:RECORDED_BY]->(er:ExtractionRun) "
                "OPTIONAL MATCH (st:Stage)-[:SELECTS_SNAPSHOT]->(s) "
                "OPTIONAL MATCH (p:Project)-[:HAS_SNAPSHOT]->(s) "
                "OPTIONAL MATCH (s)-[:HAS_COMPONENT]->(cs:ComponentState) "
                "OPTIONAL MATCH (cs)-[:OF_COMPONENT]->(c:Component) "
                "OPTIONAL MATCH (cs)-[:AT_COMMIT]->(cm:Commit) "
                "OPTIONAL MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph) "
                "OPTIONAL MATCH (cg)-[:HAS_FILE]->(f:File) "
                "OPTIONAL MATCH (s)-[:HAS_EVIDENCE]->(ev:Evidence) "
                "DETACH DELETE f, cg, cs, er, st, p, s, c, cm, ev",
                snapshots=snapshots,
                database_="neo4j",
            )
            driver.execute_query(
                "MATCH (n:Observation) WHERE n.snapshot_id IN $snapshots DETACH DELETE n",
                snapshots=snapshots,
                database_="neo4j",
            )
            driver.execute_query(
                "MATCH (n) WHERE (n:Table OR n:Datastore) AND n.snapshot_id IN $snapshots "
                "DETACH DELETE n",
                snapshots=snapshots,
                database_="neo4j",
            )


def handoff(snapshot, entities=None, relationships=None):
    if entities is None:
        span = SourceSpan(
            repo_id="source-repo",
            path="src/Service.java",
            commit_sha="a" * 40,
            start_line=2,
            end_line=8,
            start_column=0,
            end_column=12,
        )
        entities = [
            SymbolObservationFact(
                record_id=sha256(f"{snapshot}:located".encode()).hexdigest(),
                snapshot_id=snapshot,
                observation_id="located",
                kind="class",
                name='Größe "注文"\nService',
                qualified_name="demo.Service",
                repo_id="owner-repo",
                source_span=span,
                extractor_name="test-extractor",
                extractor_version="1.2.3",
            ),
            SymbolObservationFact(
                record_id=sha256(f"{snapshot}:no-columns".encode()).hexdigest(),
                snapshot_id=snapshot,
                observation_id="no-columns",
                kind="file",
                name="Service.java",
                qualified_name="src/Service.java",
                repo_id="source-repo",
                source_span=span.model_copy(update={"start_column": None, "end_column": None}),
            ),
            ExternalSymbolObservationFact(
                record_id=sha256(f"{snapshot}:external".encode()).hexdigest(),
                snapshot_id=snapshot,
                observation_id="external",
                name="List",
                qualified_name="java.util.List",
            ),
            UnresolvedSymbolObservationFact(
                record_id=sha256(f"{snapshot}:unresolved".encode()).hexdigest(),
                snapshot_id=snapshot,
                observation_id="unresolved",
                kind="class",
                name="Missing",
                qualified_name="demo.Missing",
                repo_id="source-repo",
                source_file="",
            ),
            UnresolvedSymbolObservationFact(
                record_id=sha256(f"{snapshot}:unknown".encode()).hexdigest(),
                snapshot_id=snapshot,
                observation_id="unknown",
                kind="method",
                name="unknown",
                qualified_name="unknown",
            ),
        ]
    relationships = relationships or []
    return RelationshipHandoffResult(
        entity_count=len(entities),
        relationship_count=len(relationships),
        snapshot_id=snapshot,
        all_entities={fact.record_id: fact for fact in entities},
        all_relationships={fact.record_id: fact for fact in relationships},
    )


def relationship(snapshot, name="edge", **updates):
    return RelationshipFact.model_validate(
        {
            "record_id": sha256(f"{snapshot}:relationship:{name}".encode()).hexdigest(),
            "snapshot_id": snapshot,
            "relationship_type": "REFERENCES",
            "source_observation_id": "located",
            "target_observation_id": "external",
        }
        | updates
    )


def relationship_facts(snapshot):
    span = SourceSpan(
        repo_id="edge-repo",
        path="src/Service.java",
        commit_sha="b" * 40,
        start_line=3,
        end_line=5,
        start_column=0,
        end_column=10,
    )
    return [
        relationship(
            snapshot,
            "rich",
            evidence_ids=["evidence-a", "evidence-b"],
            source_span=span,
            source_edge_id="",
            original_relationship_type="references",
            original_edge={
                "source": "raw-source",
                "target": "raw-target",
                "details": {"values": [None, True, 3, 2.5, {"text": 'Größe "注文"\n'}]},
            },
            extractor_name="test-extractor",
            extractor_version="1.2.3",
        ),
        relationship(snapshot, "parallel", original_edge={}),
        relationship(
            snapshot,
            "unknown-type",
            relationship_type="custom`reference",
            source_observation_id="unresolved",
            target_observation_id="located",
            source_edge_id="raw-edge",
        ),
        relationship(
            snapshot,
            "self-loop",
            relationship_type="CALLS",
            source_observation_id="located",
            target_observation_id="located",
            source_span=span.model_copy(update={"start_column": None, "end_column": None}),
        ),
    ]


def records_by_id(entities):
    return {key: fact.to_record_dict() for key, fact in entities.items()}


def test_load_observation_neighbors_round_trip(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    other_snapshot = f"{snapshot}-other"
    writer.persist_handoff(original)
    writer.persist_handoff(
        handoff(other_snapshot, relationships=relationship_facts(other_snapshot))
    )

    result = writer.load_observation_neighbors(snapshot, "located")
    assert result.snapshot_id == snapshot
    assert result.all_relationships == original.all_relationships
    assert result.relationship_count == 4  # Includes the self-loop and parallel edges.
    assert result.all_entities == {
        key: fact
        for key, fact in original.all_entities.items()
        if fact.observation_id in {"located", "external", "unresolved"}
    }

    isolated = writer.load_observation_neighbors(snapshot, "no-columns")
    assert isolated.entity_count == 1
    assert not isolated.all_relationships
    assert writer.load_observation_neighbors(other_snapshot, "missing").entity_count == 0


def test_persists_all_entity_categories_and_directed_relationships(database):
    driver, snapshot = database
    relationship = RelationshipFact(
        record_id="e" * 64,
        snapshot_id=snapshot,
        relationship_type="REFERENCES",
        source_observation_id="located",
        target_observation_id="external",
    )
    original = replace(
        handoff(snapshot),
        relationship_count=1,
        all_relationships={relationship.record_id: relationship},
    )
    Neo4jPersistenceWriter(driver).persist_handoff(original)

    records, _, _ = driver.execute_query(
        "MATCH (n:Observation {snapshot_id: $snapshot}) RETURN properties(n) AS props, "
        "labels(n) AS labels",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert len(records) == len(original.all_entities)
    assert {row["props"]["record_id"] for row in records} == set(original.all_entities)
    for row in records:
        assert set(row["labels"]) == {"Observation", row["props"]["record_type"]}
        assert all(not isinstance(value, dict) for value in row["props"].values())
    edges, _, _ = driver.execute_query(
        "MATCH (source:Observation {snapshot_id: $snapshot})-[r]->(target:Observation) "
        "RETURN source.observation_id AS source, target.observation_id AS target, "
        "type(r) AS type, r.record_id AS record_id",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert [row.data() for row in edges] == [
        {
            "source": "located",
            "target": "external",
            "type": "REFERENCES",
            "record_id": relationship.record_id,
        }
    ]


def test_reconstructs_identical_json_records(database, tmp_path):
    driver, snapshot = database
    original = handoff(snapshot)
    expected_path = tmp_path / "entities.jsonl"
    actual_path = tmp_path / "restored.jsonl"
    write_jsonl_records(
        sorted(original.all_entities.values(), key=lambda fact: fact.record_id), expected_path
    )

    writer = Neo4jPersistenceWriter(driver)
    writer.persist_handoff(original)
    restored = writer.load_entities(snapshot)
    assert restored == original.all_entities
    write_jsonl_records(sorted(restored.values(), key=lambda fact: fact.record_id), actual_path)

    expected = [json.loads(line) for line in expected_path.read_text(encoding="utf-8").splitlines()]
    actual = [json.loads(line) for line in actual_path.read_text(encoding="utf-8").splitlines()]
    assert len(actual) == len(expected)
    assert {row["recordId"]: row for row in actual} == {row["recordId"]: row for row in expected}


def test_replacement_removes_old_nodes_and_properties_without_duplicates(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot)
    writer.persist_handoff(original)
    source, _, external, unresolved, _ = original.all_entities.values()
    replacements = [
        source.model_copy(
            update={
                "name": "Updated",
                "source_span": source.source_span.model_copy(
                    update={"start_column": None, "end_column": None}
                ),
            }
        ),
        unresolved.model_copy(update={"repo_id": None, "source_file": None}),
        external.model_copy(
            update={
                "record_id": "f" * 64,
                "observation_id": "new-external",
                "name": "New",
            }
        ),
    ]
    replacement = handoff(snapshot, replacements)
    writer.persist_handoff(replacement)
    writer.persist_handoff(replacement)

    restored = writer.load_entities(snapshot)
    assert restored == replacement.all_entities
    records, _, _ = driver.execute_query(
        "MATCH (n:Observation {snapshot_id: $snapshot}) RETURN count(n) AS count",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert records[0]["count"] == len(replacements)


def test_empty_replacement_preserves_other_snapshot_with_same_observation_ids(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    other_snapshot = f"{snapshot}-other"
    other = handoff(other_snapshot, relationships=relationship_facts(other_snapshot))
    writer.persist_handoff(original)
    writer.persist_handoff(other)
    assert records_by_id(writer.load_entities(snapshot)) == records_by_id(original.all_entities)

    writer.persist_handoff(handoff(snapshot, []))
    assert writer.load_entities(snapshot) == {}
    assert writer.load_relationships(snapshot) == {}
    assert records_by_id(writer.load_entities(other.snapshot_id)) == records_by_id(
        other.all_entities
    )
    assert writer.load_relationships(other.snapshot_id) == other.all_relationships


def test_reading_absent_snapshot_returns_empty_dictionary(database):
    driver, snapshot = database
    assert Neo4jPersistenceWriter(driver).load_entities(snapshot) == {}
    assert Neo4jPersistenceWriter(driver).load_relationships(snapshot) == {}


def test_failed_replacement_rolls_back_deletion(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    writer.persist_handoff(original)
    external = next(
        fact
        for fact in original.all_entities.values()
        if isinstance(fact, ExternalSymbolObservationFact)
    )
    duplicate = external.model_copy(update={"record_id": "f" * 64})

    with pytest.raises(ConstraintError):
        writer.persist_handoff(handoff(snapshot, [external, duplicate]))

    assert writer.load_entities(snapshot) == original.all_entities
    assert writer.load_relationships(snapshot) == original.all_relationships


def test_reconstructs_identical_relationship_records_and_native_graph(database, tmp_path):
    driver, snapshot = database
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    expected_path = tmp_path / "relationships.jsonl"
    actual_path = tmp_path / "restored-relationships.jsonl"
    write_jsonl_records(
        sorted(original.all_relationships.values(), key=lambda fact: fact.record_id), expected_path
    )
    writer = Neo4jPersistenceWriter(driver)
    writer.persist_handoff(original)
    restored = writer.load_relationships(snapshot)
    assert restored == original.all_relationships
    assert writer.load_entities(snapshot) == original.all_entities
    write_jsonl_records(sorted(restored.values(), key=lambda fact: fact.record_id), actual_path)
    expected = [json.loads(line) for line in expected_path.read_text(encoding="utf-8").splitlines()]
    actual = [json.loads(line) for line in actual_path.read_text(encoding="utf-8").splitlines()]
    assert len(actual) == len(expected)
    assert {row["recordId"]: row for row in actual} == {row["recordId"]: row for row in expected}

    edges, _, _ = driver.execute_query(
        "MATCH (source:Observation {snapshot_id: $snapshot})-[r]->(target:Observation) "
        "RETURN source.observation_id AS source, target.observation_id AS target, "
        "type(r) AS type, properties(r) AS props",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert len(edges) == len(original.all_relationships)
    for edge in edges:
        fact = original.all_relationships[edge["props"]["record_id"]]
        assert (edge["source"], edge["target"], edge["type"]) == (
            fact.source_observation_id,
            fact.target_observation_id,
            fact.relationship_type,
        )
        assert all(not isinstance(value, dict) for value in edge["props"].values())


def test_relationship_replacement_removes_stale_edges_and_properties(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    facts = relationship_facts(snapshot)
    writer.persist_handoff(handoff(snapshot, relationships=facts))
    replacement = facts[0].model_copy(
        update={
            "source_span": None,
            "original_edge": None,
            "original_relationship_type": None,
            "source_edge_id": None,
            "evidence_ids": [],
        }
    )
    updated = handoff(snapshot, relationships=[replacement])
    writer.persist_handoff(updated)
    writer.persist_handoff(updated)
    assert writer.load_relationships(snapshot) == updated.all_relationships
    edges, _, _ = driver.execute_query(
        "MATCH (:Observation {snapshot_id: $snapshot})-[r]->() RETURN count(r) AS count",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert edges[0]["count"] == 1

    writer.persist_handoff(handoff(snapshot))
    assert writer.load_relationships(snapshot) == {}
    assert writer.load_entities(snapshot) == updated.all_entities


@pytest.mark.parametrize("role", ["source", "target"])
@pytest.mark.parametrize("exists_in_other_snapshot", [False, True])
def test_missing_endpoints_roll_back_nodes_and_edges(database, role, exists_in_other_snapshot):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    writer.persist_handoff(original)
    if exists_in_other_snapshot:
        other_snapshot = f"{snapshot}-other"
        other = handoff(
            other_snapshot,
            entities=[
                ExternalSymbolObservationFact(
                    record_id="f" * 64,
                    snapshot_id=other_snapshot,
                    observation_id="missing",
                    name="Other snapshot only",
                    qualified_name="other.Missing",
                )
            ],
        )
        writer.persist_handoff(other)

    invalid = relationship(snapshot, "invalid", **{f"{role}_observation_id": "missing"})
    entities = [
        fact.model_copy(update={"name": "Should roll back"})
        for fact in original.all_entities.values()
    ]
    with pytest.raises(ValueError) as error:
        writer.persist_handoff(handoff(snapshot, entities=entities, relationships=[invalid]))
    assert invalid.record_id in str(error.value)
    assert role in str(error.value)
    assert "missing" in str(error.value)
    assert snapshot in str(error.value)
    assert writer.load_entities(snapshot) == original.all_entities
    assert writer.load_relationships(snapshot) == original.all_relationships
    if exists_in_other_snapshot:
        assert writer.load_entities(other_snapshot) == other.all_entities


@pytest.mark.parametrize(
    "relationship_type", ["REFERENCES", "custom`reference", r"custom\u0060type"]
)
def test_relationship_record_id_is_unique_within_native_type(database, relationship_type):
    driver, snapshot = database
    fact = relationship(snapshot, relationship_type=relationship_type)
    writer = Neo4jPersistenceWriter(driver)
    writer.persist_handoff(handoff(snapshot, relationships=[fact]))
    with pytest.raises(ConstraintError):
        driver.execute_query(
            "MATCH (source:Observation {snapshot_id: $snapshot, observation_id: 'located'}), "
            "(target:Observation {snapshot_id: $snapshot, observation_id: 'external'}) "
            "CREATE (source)-[:$($relationship_type) {record_id: $record_id}]->(target)",
            snapshot=snapshot,
            record_id=fact.record_id,
            relationship_type=relationship_type,
            database_="neo4j",
        )
    assert writer.load_relationships(snapshot) == {fact.record_id: fact}


def test_persists_extended_context_and_verifies_ownership_paths(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    commit_sha = "a" * 40
    identity = compute_snapshot_identity(
        {"source-repo": commit_sha, "owner-repo": commit_sha},
        [{"name": "test-extractor", "version": "1.2.3"}],
        {"graphMode": "per-component"},
    )
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    sources = [
        {
            "repoId": "source-repo",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit_sha,
            "publicUrl": "https://example.test/org/source-repo",
            "path": "src/Service.java",
            "language": "java",
            "sizeBytes": 120,
            "contentSha256": "c" * 64,
            "content": "\n".join(f"// line {i}" for i in range(1, 10)),
        },
        {
            "repoId": "source-repo",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit_sha,
            "publicUrl": "https://example.test/org/source-repo",
            "path": "Dockerfile",
            "language": "dockerfile",
            "sizeBytes": 20,
            "contentSha256": "d" * 64,
            "content": "FROM scratch\n",
        },
    ]
    context = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-{snapshot}",
        snapshot_identity=identity,
        sources=sources,
        project_id=f"project-{snapshot}",
        project_name="Test Project",
        stage_id="step-05",
        ordinal=5,
        has_run_metadata=True,
    )

    writer.persist_handoff(original, context=context)

    rows, _, _ = driver.execute_query(
        "MATCH (p:Project {project_id: $project_id})-[:HAS_STAGE]->(st:Stage)"
        "-[:SELECTS_SNAPSHOT]->(s:Snapshot {snapshot_id: $snapshot})"
        "-[:HAS_COMPONENT]->(cs:ComponentState)-[:OF_COMPONENT]->(c:Component) "
        "MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph)-[:HAS_FILE]->(f:File) "
        "OPTIONAL MATCH (f)-[:DECLARES]->(obs:Observation) "
        "RETURN p.project_id AS project_id, st.stage_id AS stage_id, "
        "s.analysis_id AS analysis_id, s.source_snapshot_id AS source_snapshot_id, "
        "c.repo_id AS repo_id, f.path AS path, f.extraction_status AS extraction_status, "
        "count(obs) AS declared_count ORDER BY f.path",
        project_id=f"project-{snapshot}",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert [(r["stage_id"], r["repo_id"], r["path"], r["extraction_status"]) for r in rows] == [
        ("step-05", "source-repo", "Dockerfile", "unextracted"),
        ("step-05", "source-repo", "src/Service.java", "extracted"),
    ]
    assert rows[0]["declared_count"] == 0
    assert rows[1]["declared_count"] == 1
    assert rows[0]["analysis_id"] == snapshot
    assert rows[0]["source_snapshot_id"] == identity.source_snapshot_id

    ev_rows, _, _ = driver.execute_query(
        "MATCH (ev:Evidence)-[:EVIDENCES]->(obs:Observation {snapshot_id: $snapshot}) "
        "RETURN obs.observation_id AS observation_id, ev.kind AS kind, ev.locator AS locator",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert any(
        row["observation_id"] == "located" and row["kind"] == "source_span" for row in ev_rows
    )
    assert writer.load_entities(snapshot) == original.all_entities
    assert writer.load_relationships(snapshot) == original.all_relationships


def test_repeated_context_persistence_creates_no_duplicate_nodes_or_edges(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    context = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-{snapshot}",
        project_id=f"project-{snapshot}",
        stage_id="step-06",
        has_run_metadata=True,
    )

    writer.persist_handoff(original, context=context)
    writer.persist_context(context)
    writer.persist_handoff(original, context=context)

    counts, _, _ = driver.execute_query(
        "MATCH (s:Snapshot {snapshot_id: $snapshot}) "
        "OPTIONAL MATCH (p:Project {project_id: $project_id}) "
        "OPTIONAL MATCH (st:Stage)-[:SELECTS_SNAPSHOT]->(s) "
        "OPTIONAL MATCH (s)-[:RECORDED_BY]->(er:ExtractionRun) "
        "OPTIONAL MATCH (s)-[:HAS_COMPONENT]->(cs:ComponentState) "
        "OPTIONAL MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph) "
        "OPTIONAL MATCH (cg)-[:HAS_FILE]->(f:File) "
        "RETURN count(DISTINCT p) AS projects, count(DISTINCT st) AS stages, "
        "count(DISTINCT s) AS snapshots, count(DISTINCT er) AS runs, "
        "count(DISTINCT cs) AS component_states, count(DISTINCT cg) AS code_graphs, "
        "count(DISTINCT f) AS files",
        snapshot=snapshot,
        project_id=f"project-{snapshot}",
        database_="neo4j",
    )
    row = counts[0]
    assert row["projects"] == 1
    assert row["stages"] == 1
    assert row["snapshots"] == 1
    assert row["runs"] == 1
    assert row["component_states"] == 2
    assert row["code_graphs"] == 2
    assert row["files"] == 1


def test_associates_already_persisted_snapshot_preserving_existing_facts(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    writer.persist_handoff(original)

    # Simulate legacy pre-#159 state with only :Observation nodes and edges.
    driver.execute_query(
        "MATCH (n) WHERE (n:Snapshot OR n:ExtractionRun OR n:ComponentState "
        "OR n:CodeGraph OR n:File) AND n.snapshot_id = $snapshot DETACH DELETE n",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert writer.load_entities(snapshot) == original.all_entities
    assert writer.load_relationships(snapshot) == original.all_relationships

    # First pass without project/stage/sources records missing context explicitly.
    partial_ctx = writer.associate_persisted_snapshot(snapshot)
    assert partial_ctx.project is None
    assert partial_ctx.stage is None
    assert "project" in partial_ctx.missing_context
    assert "stage" in partial_ctx.missing_context
    assert "sources" in partial_ctx.missing_context

    # Second pass supplies project and stage context non-destructively.
    enriched_ctx = writer.associate_persisted_snapshot(
        snapshot,
        project_id=f"project-{snapshot}",
        project_name="Associated Project",
        stage_id="step-06",
    )
    assert enriched_ctx.project is not None
    assert enriched_ctx.stage is not None
    loaded_ctx = writer.load_snapshot_context(snapshot)
    assert loaded_ctx["project"]["project_id"] == f"project-{snapshot}"
    assert [s["stage_id"] for s in loaded_ctx["stages"]] == ["step-06"]
    assert writer.load_entities(snapshot) == original.all_entities
    assert writer.load_relationships(snapshot) == original.all_relationships


def test_associate_without_sources_preserves_metadata_and_cleans_unassigned_stage(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    commit_sha = "a" * 40
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    sources = [
        {
            "repoId": "source-repo",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit_sha,
            "publicUrl": "https://example.test/org/source-repo",
            "path": "src/Service.java",
            "language": "java",
            "sizeBytes": 120,
            "contentSha256": "c" * 64,
            "content": "\n".join(f"// line {i}" for i in range(1, 10)),
        },
        {
            "repoId": "source-repo",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit_sha,
            "publicUrl": "https://example.test/org/source-repo",
            "path": "Dockerfile",
            "language": "dockerfile",
            "sizeBytes": 20,
            "contentSha256": "d" * 64,
            "content": "FROM scratch\n",
        },
    ]
    initial_ctx = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-{snapshot}",
        sources=sources,
        stage_id="step-05",
        ordinal=5,
        umbrella_ref="refs/tags/step-05",
        umbrella_commit_sha="b" * 40,
        has_run_metadata=True,
    )
    writer.persist_handoff(original, context=initial_ctx)

    associated = writer.associate_persisted_snapshot(
        snapshot,
        project_id=f"project-{snapshot}",
        project_name="Associated Project",
        stage_id="step-05",
    )
    assert associated.coverage.status == "partial"

    loaded_ctx = writer.load_snapshot_context(snapshot)
    assert [s["stage_key"] for s in loaded_ctx["stages"]] == [f"project-{snapshot}:step-05"]
    assert loaded_ctx["stages"][0]["umbrella_ref"] == "refs/tags/step-05"
    assert loaded_ctx["stages"][0]["umbrella_commit_sha"] == "b" * 40
    assert loaded_ctx["snapshot"]["coverage_status"] == "partial"

    comp_map = {c["component"]["repo_id"]: c for c in loaded_ctx["components"]}
    src_comp = comp_map["source-repo"]
    assert src_comp["component_state"]["origin"] == "legacy"
    files_by_path = {f["path"]: f for f in src_comp["files"]}
    assert files_by_path["src/Service.java"]["language"] == "java"
    assert files_by_path["src/Service.java"]["size_bytes"] == 120
    assert files_by_path["src/Service.java"]["extraction_status"] == "extracted"
    assert files_by_path["Dockerfile"]["extraction_status"] == "unextracted"


def test_multiple_stages_can_select_the_same_snapshot(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    project_id = f"project-{snapshot}"

    ctx_05 = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-05-{snapshot}",
        project_id=project_id,
        stage_id="step-05",
        ordinal=5,
        has_run_metadata=True,
    )
    ctx_06 = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-06-{snapshot}",
        project_id=project_id,
        stage_id="step-06",
        ordinal=6,
        has_run_metadata=True,
    )
    writer.persist_handoff(original, context=ctx_05)
    writer.persist_handoff(original, context=ctx_06)

    loaded_ctx = writer.load_snapshot_context(snapshot)
    assert sorted(s["stage_id"] for s in loaded_ctx["stages"]) == ["step-05", "step-06"]
    assert "stage_id" not in loaded_ctx["snapshot"]


def test_persists_normalized_unresolved_file_declarations_and_shared_evidence(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    commit_sha = "a" * 40
    span = SourceSpan(
        repo_id="source-repo",
        path="src/Service.java",
        commit_sha=commit_sha,
        start_line=1,
        end_line=10,
    )
    sym = SymbolObservationFact(
        record_id=sha256(f"{snapshot}:sym".encode()).hexdigest(),
        snapshot_id=snapshot,
        observation_id="sym-1",
        kind="class",
        name="Service",
        qualified_name="demo.Service",
        repo_id="source-repo",
        source_span=span,
    )
    unresolved = UnresolvedSymbolObservationFact(
        record_id=sha256(f"{snapshot}:unres".encode()).hexdigest(),
        snapshot_id=snapshot,
        observation_id="unres-win",
        kind="method",
        name="helper",
        qualified_name="demo.Service.helper",
        repo_id="source-repo",
        source_file=r"src\Service.java",
    )
    ext = ExternalSymbolObservationFact(
        record_id=sha256(f"{snapshot}:ext".encode()).hexdigest(),
        snapshot_id=snapshot,
        observation_id="ext-1",
        name="List",
        qualified_name="java.util.List",
    )
    shared_ev = "ev-shared"
    rel_a = RelationshipFact(
        record_id=sha256(f"{snapshot}:rel-a".encode()).hexdigest(),
        snapshot_id=snapshot,
        relationship_type="CALLS",
        source_observation_id="sym-1",
        target_observation_id="ext-1",
        evidence_ids=[shared_ev],
    )
    rel_b = RelationshipFact(
        record_id=sha256(f"{snapshot}:rel-b".encode()).hexdigest(),
        snapshot_id=snapshot,
        relationship_type="REFERENCES",
        source_observation_id="unres-win",
        target_observation_id="ext-1",
        evidence_ids=[shared_ev],
    )
    original = handoff(snapshot, entities=[sym, unresolved, ext], relationships=[rel_a, rel_b])
    ctx = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        sources=[{"repoId": "source-repo", "path": "src/Service.java", "commitSha": commit_sha}],
    )
    writer.persist_handoff(original, context=ctx)

    decl_rows, _, _ = driver.execute_query(
        "MATCH (f:File {snapshot_id: $snapshot, path: 'src/Service.java'})"
        "-[:DECLARES]->(o:Observation) RETURN o.observation_id AS obs_id ORDER BY obs_id",
        snapshot=snapshot,
        database_="neo4j",
    )
    assert [row["obs_id"] for row in decl_rows] == ["sym-1", "unres-win"]

    ev_rows, _, _ = driver.execute_query(
        "MATCH (ev:Evidence {evidence_id: $ev_id})-[:EVIDENCES {snapshot_id: $snapshot}]->"
        "(o:Observation) RETURN o.observation_id AS obs_id ORDER BY obs_id",
        ev_id=shared_ev,
        snapshot=snapshot,
        database_="neo4j",
    )
    assert [row["obs_id"] for row in ev_rows] == ["sym-1", "unres-win"]


def test_project_reassignment_cleans_old_project_and_unassigned_stages(database):
    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    commit_sha = "a" * 40
    proj_a = f"project-{snapshot}-a"
    proj_b = f"project-{snapshot}-b"

    try:
        unassigned_ctx = build_graph_context(
            snapshot_id=snapshot,
            entities=original.all_entities,
            relationships=original.all_relationships,
            run_id=f"run-init-{snapshot}",
            sources=[
                {
                    "repoId": "source-repo",
                    "origin": "legacy",
                    "path": "src/Service.java",
                    "commitSha": commit_sha,
                }
            ],
            stage_id="step-05",
            has_run_metadata=True,
        )
        writer.persist_handoff(original, context=unassigned_ctx)

        # Associate with proj_a first, then reassign to proj_b on step-06 and updated origin.
        writer.associate_persisted_snapshot(snapshot, project_id=proj_a, stage_id="step-05")
        writer.associate_persisted_snapshot(
            snapshot,
            project_id=proj_b,
            project_name="Project B",
            stage_id="step-06",
            sources=[
                {
                    "repoId": "source-repo",
                    "origin": "target",
                    "path": "src/Service.java",
                    "commitSha": commit_sha,
                }
            ],
        )

        loaded_ctx = writer.load_snapshot_context(snapshot)
        assert loaded_ctx["project"] is not None
        assert loaded_ctx["project"]["project_id"] == proj_b
        assert [s["stage_key"] for s in loaded_ctx["stages"]] == [f"{proj_b}:step-06"]
        comp_map = {c["component"]["repo_id"]: c for c in loaded_ctx["components"]}
        assert comp_map["source-repo"]["component_state"]["origin"] == "target"
        assert "project_id" not in comp_map["source-repo"]["component"]
        reconciled_runs = [
            r for r in loaded_ctx["extraction_runs"] if r["run_id"] == f"reconciled:{snapshot}"
        ]
        assert reconciled_runs[0]["status"] == "reconciled"
    finally:
        driver.execute_query(
            "MATCH (p:Project) WHERE p.project_id IN $projects "
            "OPTIONAL MATCH (p)-[:HAS_STAGE]->(st:Stage) "
            "DETACH DELETE st, p",
            projects=[proj_a, proj_b],
            database_="neo4j",
        )


def test_merge_node_and_merge_nodes_preserve_existing_and_key_props_by_default(database):
    from migration_assistant.adapters.outbound.neo4j_models import COMPONENT_STATE, SNAPSHOT
    from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore

    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    store = Neo4jGraphStore(driver)
    commit_sha = "a" * 40
    original = handoff(snapshot, relationships=relationship_facts(snapshot))
    ctx = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-{snapshot}",
        sources=[
            {
                "repoId": "source-repo",
                "origin": "legacy",
                "path": "src/Service.java",
                "commitSha": commit_sha,
            }
        ],
        has_run_metadata=True,
    )
    writer.persist_handoff(original, context=ctx)

    # Downstream writer merges partial additive props without repeating key fields in props.
    def _enrich_anchors(tx):
        Neo4jGraphStore.merge_node(
            tx,
            SNAPSHOT,
            key_values={"snapshot_id": snapshot},
            props={"deployment_checked": True},
        )
        Neo4jGraphStore.merge_nodes(
            tx,
            COMPONENT_STATE,
            [{"repo_id": "source-repo", "props": {"exposed_port": 8080}}],
            fixed_keys={"snapshot_id": snapshot},
        )

    store.execute_write(_enrich_anchors)

    loaded_ctx = writer.load_snapshot_context(snapshot)
    assert loaded_ctx["snapshot"] is not None
    assert loaded_ctx["snapshot"]["snapshot_id"] == snapshot
    assert loaded_ctx["snapshot"]["deployment_checked"] is True
    assert loaded_ctx["snapshot"]["analysis_id"] == snapshot

    comp_map = {c["component"]["repo_id"]: c for c in loaded_ctx["components"]}
    cs_props = comp_map["source-repo"]["component_state"]
    assert cs_props["snapshot_id"] == snapshot
    assert cs_props["repo_id"] == "source-repo"
    assert cs_props["origin"] == "legacy"
    assert cs_props["exposed_port"] == 8080


def test_associate_with_minimal_handoff_dir_preserves_neo4j_run_diagnostics(database, tmp_path):
    from migration_assistant.application.graph_context import load_handoff_context_inputs

    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    commit_sha = "a" * 40
    span = SourceSpan(
        repo_id="source-repo",
        path="src/Service.java",
        commit_sha=commit_sha,
        start_line=1,
        end_line=6,
    )
    sym = SymbolObservationFact(
        record_id=sha256(f"{snapshot}:only-sym".encode()).hexdigest(),
        snapshot_id=snapshot,
        observation_id="only-sym",
        kind="class",
        name="Service",
        qualified_name="demo.Service",
        repo_id="source-repo",
        source_span=span,
    )
    original = handoff(snapshot, entities=[sym], relationships=[])
    sources = [
        {
            "repoId": "source-repo",
            "origin": "legacy",
            "stage": "step-05",
            "commitSha": commit_sha,
            "path": "src/Service.java",
            "language": "java",
        }
    ]
    initial_ctx = build_graph_context(
        snapshot_id=snapshot,
        entities=original.all_entities,
        relationships=original.all_relationships,
        run_id=f"run-orig-{snapshot}",
        sources=sources,
        failed_sources={"source-repo": ["src/Broken.java"]},
        relationship_issue_count=2,
        handoff_issue_count=1,
        skipped_file_count=3,
        skipped_by_reason={"too_large": 3},
        loaded_by_language={"java": 1},
        has_run_metadata=True,
    )
    assert initial_ctx.coverage.status == "partial"
    writer.persist_handoff(original, context=initial_ctx)

    minimal_dir = tmp_path / f"run-orig-{snapshot}"
    minimal_dir.mkdir()
    (minimal_dir / "sources.jsonl").write_text(json.dumps(sources[0]) + "\n", encoding="utf-8")

    inputs = load_handoff_context_inputs(minimal_dir, expected_snapshot_id=snapshot)
    proj_id = f"project-{snapshot}"
    try:
        associated = writer.associate_persisted_snapshot(
            snapshot,
            project_id=proj_id,
            stage_id="step-05",
            sources=inputs.sources,
            run_id=inputs.run_id,
            failed_sources=inputs.failed_sources,
            relationship_issue_count=inputs.relationship_issue_count,
            handoff_issue_count=inputs.handoff_issue_count,
            skipped_file_count=inputs.skipped_file_count,
            skipped_by_reason=inputs.skipped_by_reason,
            loaded_by_language=inputs.loaded_by_language,
            has_run_metadata=inputs.has_run_metadata,
        )
        assert associated.coverage.status == "partial"
        assert "extraction_run_metadata" not in associated.missing_context
        assert associated.coverage.failed_sources == {"source-repo": ["src/Broken.java"]}
        assert associated.coverage.relationship_issue_count == 2
        assert associated.coverage.handoff_issue_count == 1
        assert associated.coverage.skipped_file_count == 3
        assert associated.coverage.skipped_by_reason == {"too_large": 3}

        loaded_ctx = writer.load_snapshot_context(snapshot)
        assert loaded_ctx["snapshot"]["coverage_status"] == "partial"
        assert "extraction_run_metadata" not in loaded_ctx["snapshot"]["missing_context"]
    finally:
        driver.execute_query(
            "MATCH (p:Project {project_id: $proj_id}) "
            "OPTIONAL MATCH (p)-[:HAS_STAGE]->(st:Stage) DETACH DELETE st, p",
            proj_id=proj_id,
            database_="neo4j",
        )


def test_persists_database_access_round_trip_and_cleans_up_on_snapshot_replacement(database):
    from test_database_access import build_step_06_monolith_and_db2_fixture

    driver, snapshot = database
    writer = Neo4jPersistenceWriter(driver)
    sources, entities = build_step_06_monolith_and_db2_fixture(snapshot)
    initial_handoff = RelationshipHandoffResult(
        snapshot_id=snapshot,
        entity_count=len(entities),
        relationship_count=0,
        all_entities=entities,
        all_relationships={},
    )
    ctx = build_graph_context(
        snapshot_id=snapshot,
        entities=entities,
        relationships={},
        sources=sources,
        stage_id="step-06",
        has_run_metadata=True,
    )
    db_graph = extract_database_access(
        snapshot_id=snapshot,
        sources=sources,
        entities=entities,
    )

    writer.persist_handoff(initial_handoff, context=ctx)
    writer.persist_database_access(db_graph)
    writer.persist_database_access(db_graph)

    restored = writer.load_database_access(snapshot)
    assert restored == db_graph
    assert writer.load_entities(snapshot) == entities

    mono_product_reads = writer.query_component_table_access(
        snapshot,
        repo_id="legacy-example-monolith",
        datastore_kind="db2",
        access_kinds=["read"],
        table_canonical_name="product",
    )
    assert len(mono_product_reads) == 1
    assert mono_product_reads[0]["source_name"] == ".loadProduct()"
    assert mono_product_reads[0]["datastore_host"] == "storefront-db2"
    assert mono_product_reads[0]["database_name"] == "ORDERDB"

    # Replacing the snapshot removes prior Table and Datastore nodes for this snapshot cleanly.
    writer.persist_handoff(handoff(snapshot, []))
    empty_db = writer.load_database_access(snapshot)
    assert empty_db.datastores == []
    assert empty_db.tables == []
    assert empty_db.accesses == []
