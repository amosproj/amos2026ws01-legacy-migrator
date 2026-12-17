"""Read a stage's selected snapshot from Neo4j (#161).

The unit tests need no database. The integration tests need a disposable server
(see ``test_neo4j_persistence.py`` for the ``docker run`` line) and run with:
    NEO4J_TEST_URI=bolt://localhost:17687 uv run --locked --project .. pytest \
        tests/test_neo4j_stage_graph.py -q
"""

import os
from hashlib import sha256
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from neo4j import READ_ACCESS, GraphDatabase
from neo4j.exceptions import Neo4jError

from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.adapters.outbound.neo4j_stage_graph import (
    AmbiguousStage,
    StageNotLoaded,
    StageSnapshot,
    choose_snapshot,
    load_stage_graph,
)
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipFact,
    SnapshotIdentity,
    SymbolObservationFact,
)
from shared_contracts.snapshot_identity import compute_snapshot_identity
from shared_contracts.source_span import SourceSpan

OLDER_RUN = "20261128T100000Z-older"
NEWER_RUN = "20261129T100000Z-newer"


# --- choosing the snapshot of a stage (decision A) ----------------------------


def test_stage_without_snapshot_is_not_loaded() -> None:
    with pytest.raises(StageNotLoaded, match="stage step-05 is not loaded in the graph"):
        choose_snapshot("step-05", [])


def test_single_snapshot_is_used_even_without_a_timestamped_run() -> None:
    only = StageSnapshot("snap-a", ("reconciled:snap-a",))
    assert choose_snapshot("step-05", [only]) is only


def test_several_snapshots_use_the_one_with_the_newest_run() -> None:
    # Re-ingesting a stage after a code or extractor change selects a second
    # snapshot; the newest run wins, like the newest run folder did before.
    older = StageSnapshot("snap-a", (OLDER_RUN,))
    newer = StageSnapshot("snap-b", ("snapshot-run:snap-b", NEWER_RUN))
    assert choose_snapshot("step-05", [newer, older]) is newer
    assert choose_snapshot("step-05", [older, newer]) is newer


@pytest.mark.parametrize(
    "run_ids",
    [
        pytest.param(("reconciled:snap-b",), id="one-snapshot-without-timestamped-run"),
        pytest.param((), id="one-snapshot-without-run"),
        pytest.param((OLDER_RUN,), id="same-newest-run"),
    ],
)
def test_several_snapshots_without_a_clear_newest_run_are_ambiguous(
    run_ids: tuple[str, ...],
) -> None:
    snapshots = [StageSnapshot("snap-a", (OLDER_RUN,)), StageSnapshot("snap-b", run_ids)]
    with pytest.raises(AmbiguousStage) as caught:
        choose_snapshot("step-05", snapshots)
    assert caught.value.snapshot_ids == ["snap-a", "snap-b"]
    assert str(caught.value) == (
        "stage step-05 selects 2 snapshots and the newest run cannot be decided"
    )


def test_newest_run_id_ignores_runs_without_a_time() -> None:
    snapshot = StageSnapshot("snap", ("reconciled:snap", OLDER_RUN, NEWER_RUN, "snapshot-run:x"))
    assert snapshot.newest_run_id == NEWER_RUN
    assert StageSnapshot("snap", ("reconciled:snap",)).newest_run_id is None


def test_load_stage_graph_reads_in_one_read_only_transaction() -> None:
    driver = MagicMock()
    session = driver.session.return_value.__enter__.return_value
    session.execute_read.return_value = "graph"

    assert load_stage_graph(driver, "step-05", database="db") == "graph"

    driver.session.assert_called_once_with(database="db", default_access_mode=READ_ACCESS)
    session.execute_read.assert_called_once()
    assert session.execute_read.call_args.args[1] == "step-05"
    session.execute_write.assert_not_called()
    session.run.assert_not_called()


# --- real Neo4j ----------------------------------------------------------------

neo4j_required = pytest.mark.skipif(
    not os.environ.get("NEO4J_TEST_URI"),
    reason="set NEO4J_TEST_URI to a disposable Neo4j server to run integration tests",
)


@pytest.fixture
def graph():
    """A driver plus a unique step_id; removes everything written for it."""
    step_id = f"stage-graph-test-{uuid4().hex}"
    with GraphDatabase.driver(
        os.environ["NEO4J_TEST_URI"], auth=("neo4j", "test-only-password")
    ) as driver:
        driver.verify_connectivity()
        try:
            yield driver, step_id
        finally:
            prefix = f"{step_id}-"
            for query in (
                "MATCH (n) WHERE n.snapshot_id STARTS WITH $prefix DETACH DELETE n",
                "MATCH (n:Stage|Project|ExtractionRun) WHERE n.stage_key CONTAINS $step_id "
                "OR n.project_id STARTS WITH $prefix OR n.run_id CONTAINS $step_id "
                "DETACH DELETE n",
            ):
                driver.execute_query(query, prefix=prefix, step_id=step_id, database_="neo4j")


COMMIT = "a" * 40


def _persist(
    driver, step_id: str, name: str, run_id: str
) -> tuple[RelationshipHandoffResult, SnapshotIdentity]:
    """Persist one small snapshot selected by ``step_id`` and recorded by ``run_id``."""
    snapshot = f"{step_id}-{name}"
    span = SourceSpan(
        repo_id="source-repo", path="src/Service.java", commit_sha=COMMIT, start_line=2, end_line=8
    )

    def record_id(name: str) -> str:
        return sha256(f"{snapshot}:{name}".encode()).hexdigest()

    service = SymbolObservationFact.model_validate(
        {
            "record_id": record_id("service"),
            "snapshot_id": snapshot,
            "observation_id": "service",
            "kind": "class",
            "name": "Service",
            "qualified_name": "demo.Service",
            "repo_id": "source-repo",
            "source_span": span,
        }
    )
    listing = ExternalSymbolObservationFact.model_validate(
        {
            "record_id": record_id("list"),
            "snapshot_id": snapshot,
            "observation_id": "list",
            "name": "List",
            "qualified_name": "java.util.List",
        }
    )
    edge = RelationshipFact.model_validate(
        {
            "record_id": record_id("edge"),
            "snapshot_id": snapshot,
            "relationship_type": "IMPORTS",
            "source_observation_id": "service",
            "target_observation_id": "list",
            "source_span": span,
        }
    )
    handoff = RelationshipHandoffResult(
        entity_count=2,
        relationship_count=1,
        snapshot_id=snapshot,
        all_entities={fact.record_id: fact for fact in (service, listing)},
        all_relationships={edge.record_id: edge},
    )
    identity = compute_snapshot_identity(
        {"source-repo": COMMIT}, [{"name": "graphify", "version": "test"}], {}
    )
    sources = [
        {
            "repoId": "source-repo",
            "stage": step_id,
            "commitSha": COMMIT,
            "path": path,
            "contentSha256": sha256(content.encode()).hexdigest(),
            "content": content,
        }
        for path, content in (
            ("src/Service.java", "\n".join(f"// line {i}" for i in range(1, 10))),
            ("Dockerfile", "FROM scratch\n"),
        )
    ]
    context = build_graph_context(
        snapshot_id=snapshot,
        entities=handoff.all_entities,
        relationships=handoff.all_relationships,
        run_id=f"{run_id}-{step_id}",
        snapshot_identity=identity,
        sources=sources,
        project_id=f"{step_id}-project",
        stage_id=step_id,
        has_run_metadata=True,
    )
    Neo4jPersistenceWriter(driver).persist_handoff(handoff, context=context)
    return handoff, identity


@neo4j_required
def test_reads_the_persisted_snapshot_of_a_stage(graph) -> None:
    driver, step_id = graph
    handoff, identity = _persist(driver, step_id, "only", OLDER_RUN)

    stage = load_stage_graph(driver, step_id)

    assert stage.step_id == step_id
    assert stage.snapshot_id == handoff.snapshot_id
    assert stage.entities == handoff.all_entities
    assert stage.relationships == handoff.all_relationships
    assert stage.snapshot_identity_json is not None
    assert SnapshotIdentity.model_validate_json(stage.snapshot_identity_json) == identity
    # Files come straight from File nodes, with the hashes from the inventory.
    assert [(f["repo_id"], f["path"], f["extraction_status"]) for f in stage.files] == [
        ("source-repo", "Dockerfile", "unextracted"),
        ("source-repo", "src/Service.java", "extracted"),
    ]
    assert stage.files[0]["content_sha256"] == sha256(b"FROM scratch\n").hexdigest()
    assert all(f["commit_sha"] == COMMIT for f in stage.files)


@neo4j_required
def test_reads_the_snapshot_with_the_newest_run_when_a_stage_has_several(graph) -> None:
    driver, step_id = graph
    _persist(driver, step_id, "older", OLDER_RUN)
    newer, _ = _persist(driver, step_id, "newer", NEWER_RUN)

    assert load_stage_graph(driver, step_id).snapshot_id == newer.snapshot_id


@neo4j_required
def test_unknown_stage_is_not_loaded(graph) -> None:
    driver, step_id = graph
    with pytest.raises(StageNotLoaded):
        load_stage_graph(driver, step_id)


@neo4j_required
def test_read_transactions_cannot_write(graph) -> None:
    # The mechanism load_stage_graph uses: Neo4j itself rejects writes in it.
    driver, step_id = graph
    with (
        driver.session(database="neo4j", default_access_mode=READ_ACCESS) as session,
        pytest.raises(Neo4jError),
    ):
        session.execute_read(
            lambda tx: tx.run("CREATE (:Stage {stage_key: $key})", key=step_id).consume()
        )
    records, _, _ = driver.execute_query(
        "MATCH (s:Stage {stage_key: $key}) RETURN count(s) AS n", key=step_id, database_="neo4j"
    )
    assert records[0]["n"] == 0
