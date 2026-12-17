"""``load_stage_for`` reads a stage from Neo4j and builds ``StageData`` (#161).

No database is needed: ``stage_graph_from_run`` turns a hand-made run folder into
the ``StageGraph`` Neo4j would return for it, and the driver is replaced. The
real Neo4j round trip is in ``code-ingestion-pipeline/tests/test_neo4j_stage_graph.py``.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from neo4j.exceptions import AuthError, ServiceUnavailable

from app import comparison_source
from app.comparison_source import (
    DRIVER_SETTINGS,
    UNREACHABLE,
    ComparisonSourceUnavailable,
    load_stage_for,
    stage_data_from_graph,
)
from app.stage_compare import StageDataError, load_stage
from migration_assistant.adapters.outbound.neo4j_stage_graph import (
    AmbiguousStage,
    StageGraph,
    StageNotLoaded,
)
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    RelationshipFact,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)
from tests.test_stage_compare import RunBuilder, _later, _sha

FACT_TYPES: dict[str, Any] = {
    "SymbolObservation": SymbolObservationFact,
    "ExternalSymbolObservation": ExternalSymbolObservationFact,
    "UnresolvedSymbolObservation": UnresolvedSymbolObservationFact,
}


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def stage_graph_from_run(run_dir: Path) -> StageGraph:
    """The ``StageGraph`` Neo4j holds after persisting this run folder.

    Like Neo4j, it keeps only relationships whose two endpoints are entities.
    """
    entities = {}
    for line in _lines(run_dir / "entities.jsonl"):
        fact = FACT_TYPES[json.loads(line)["recordType"]].from_json(line)
        entities[fact.record_id] = fact
    observation_ids = {fact.observation_id for fact in entities.values()}
    relationships = {}
    for line in _lines(run_dir / "relationships.jsonl"):
        fact = RelationshipFact.from_json(line)
        if {fact.source_observation_id, fact.target_observation_id} <= observation_ids:
            relationships[fact.record_id] = fact
    sources = [json.loads(line) for line in _lines(run_dir / "sources.jsonl")]
    identity_json = (run_dir / "snapshot-identity.json").read_text(encoding="utf-8")
    return StageGraph(
        step_id=run_dir.parent.name,  # RunBuilder writes <root>/<stage>/run
        snapshot_id=json.loads(identity_json)["snapshotId"],
        snapshot_identity_json=identity_json,
        files=[
            {
                "repo_id": row["repoId"],
                "path": row["path"],
                "commit_sha": row["commitSha"],
                "content_sha256": row["contentSha256"],
                "extraction_status": "extracted",
            }
            for row in sources
        ],
        entities=entities,
        relationships=relationships,
    )


# --- StageGraph -> StageData ---------------------------------------------------


def test_graph_stage_matches_the_saved_run(tmp_path: Path) -> None:
    run_dir = _later(tmp_path)
    saved = load_stage(run_dir)

    data = stage_data_from_graph(stage_graph_from_run(run_dir))

    assert data.run_dir == Path("neo4j", "step-b")
    assert (data.stage, data.snapshot_id, data.members) == (
        saved.stage,
        saved.snapshot_id,
        saved.members,
    )
    assert data.files == saved.files
    assert data.symbols == saved.symbols
    assert data.relationships == saved.relationships
    # Neo4j cannot hold an edge to a missing endpoint, so nothing is unmapped.
    assert (saved.unmapped_relationships, data.unmapped_relationships) == (1, 0)
    # Relationship evidence is rebuilt from the source span; the hand-made edges
    # have none, so their evidence is empty (real edges are covered in step 6).
    assert set(map(tuple, data.relationship_evidence.values())) == {()}


def test_files_seen_only_in_symbol_spans_are_not_inventory(tmp_path: Path) -> None:
    graph = stage_graph_from_run(_later(tmp_path))
    observed = {"repo_id": "alpha", "path": "Gen.java", "extraction_status": "observed_only"}

    data = stage_data_from_graph(replace(graph, files=[*graph.files, observed]))

    assert ("alpha", "Gen.java") not in data.files


def _problems(graph: StageGraph) -> list[str]:
    with pytest.raises(StageDataError) as caught:
        stage_data_from_graph(graph)
    assert caught.value.run_dir == Path("neo4j", graph.step_id)
    return caught.value.problems


def test_file_without_content_hash_is_insufficient_data(tmp_path: Path) -> None:
    graph = stage_graph_from_run(_later(tmp_path))
    files = [dict(graph.files[0], content_sha256=None), *graph.files[1:]]

    assert _problems(replace(graph, files=files)) == [
        "File alpha:Main.java is missing field 'contentSha256'",
        "observation "
        + next(iter(graph.entities.values())).observation_id
        + " symbol file alpha:Main.java is not in the graph",
    ]


def test_component_without_files_is_insufficient_data(tmp_path: Path) -> None:
    run = RunBuilder(tmp_path, "step-a", {"alpha": "a1", "beta": "b1"})
    run.file("alpha", "Main.java", "class Main {}")
    graph = stage_graph_from_run(run.write())

    assert _problems(graph) == ["the graph has no files for component beta"]


def test_file_at_another_commit_is_insufficient_data(tmp_path: Path) -> None:
    graph = stage_graph_from_run(_later(tmp_path))
    files = [dict(graph.files[0], commit_sha="f" * 40), *graph.files[1:]]

    assert _problems(replace(graph, files=files)) == [
        f"File alpha:Main.java alpha commit {'f' * 40} does not match "
        f"the stored snapshot identity commit {_sha('a2', 40)}"
    ]


@pytest.mark.parametrize(
    ("identity_json", "problem"),
    [
        (None, "the snapshot has no stored snapshot identity"),
        ("{}", "the stored snapshot identity is not valid"),
    ],
    ids=["missing", "invalid"],
)
def test_missing_or_invalid_identity_is_insufficient_data(
    tmp_path: Path, identity_json: str | None, problem: str
) -> None:
    graph = stage_graph_from_run(_later(tmp_path))
    assert _problems(replace(graph, snapshot_identity_json=identity_json)) == [problem]


def test_identity_of_another_snapshot_is_insufficient_data(tmp_path: Path) -> None:
    graph = stage_graph_from_run(_later(tmp_path))
    assert _problems(replace(graph, snapshot_id="other")) == [
        f"the stored snapshot identity names snapshot {_sha('snapshot-step-b')}, not other"
    ]


# --- load_stage_for: settings, connection and error mapping --------------------


@pytest.fixture
def neo4j_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_URI", "bolt://graph.internal:7687")
    monkeypatch.setenv("NEO4J_USER", "reader")
    monkeypatch.setenv("NEO4J_PASSWORD", "secret-password")


@pytest.fixture
def connect(monkeypatch: pytest.MonkeyPatch, neo4j_env: None) -> MagicMock:
    """Replace ``GraphDatabase.driver`` and return the replacement."""
    factory = MagicMock()
    monkeypatch.setattr(comparison_source.GraphDatabase, "driver", factory)
    return factory


@pytest.fixture
def driver(connect: MagicMock) -> MagicMock:
    """The driver ``load_stage_for`` opens (``with GraphDatabase.driver(...) as driver``)."""
    return connect.return_value.__enter__.return_value


def _serve(monkeypatch: pytest.MonkeyPatch, result: StageGraph | Exception) -> MagicMock:
    load = MagicMock(side_effect=result) if isinstance(result, Exception) else MagicMock()
    if not isinstance(result, Exception):
        load.return_value = result
    monkeypatch.setattr(comparison_source, "load_stage_graph", load)
    return load


def test_load_stage_for_connects_with_the_environment_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, connect: MagicMock, driver: MagicMock
) -> None:
    load = _serve(monkeypatch, stage_graph_from_run(_later(tmp_path)))

    data = load_stage_for("step-b")

    assert data.stage == "step-b"
    connect.assert_called_once_with(
        "bolt://graph.internal:7687", auth=("reader", "secret-password"), **DRIVER_SETTINGS
    )
    driver.verify_connectivity.assert_called_once_with()
    load.assert_called_once_with(driver, "step-b")


def test_uri_defaults_to_localhost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, connect: MagicMock
) -> None:
    monkeypatch.delenv("NEO4J_URI")
    _serve(monkeypatch, stage_graph_from_run(_later(tmp_path)))

    load_stage_for("step-b")

    assert connect.call_args.args == ("bolt://localhost:7687",)


@pytest.mark.parametrize("missing", ["NEO4J_USER", "NEO4J_PASSWORD"])
def test_missing_credentials_are_unavailable_without_connecting(
    monkeypatch: pytest.MonkeyPatch, connect: MagicMock, missing: str
) -> None:
    monkeypatch.delenv(missing)
    load = _serve(monkeypatch, StageNotLoaded("step-b"))

    with pytest.raises(ComparisonSourceUnavailable, match="Set NEO4J_USER and NEO4J_PASSWORD"):
        load_stage_for("step-b")

    connect.assert_not_called()
    load.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        ServiceUnavailable("Couldn't connect to graph.internal:7687"),
        AuthError("The client is unauthorized due to authentication failure."),
    ],
    ids=["unreachable", "wrong-credentials"],
)
def test_unreachable_or_refusing_neo4j_is_unavailable_without_details(
    monkeypatch: pytest.MonkeyPatch, driver: MagicMock, error: Exception
) -> None:
    driver.verify_connectivity.side_effect = error

    with pytest.raises(ComparisonSourceUnavailable) as caught:
        load_stage_for("step-b")

    assert str(caught.value) == UNREACHABLE


def test_failing_read_is_unavailable(monkeypatch: pytest.MonkeyPatch, driver: MagicMock) -> None:
    # driver: verify_connectivity succeeds, the read itself fails
    _serve(monkeypatch, ServiceUnavailable("connection lost"))

    with pytest.raises(ComparisonSourceUnavailable, match="not reachable"):
        load_stage_for("step-b")


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (StageNotLoaded("step-b"), "stage is not loaded in the graph"),
        (
            AmbiguousStage("step-b", ["snap-a", "snap-b"]),
            "stage selects 2 snapshots and the newest run cannot be decided",
        ),
        (KeyError("record_type"), "stored graph data is not valid"),
    ],
    ids=["not-loaded", "ambiguous", "invalid-stored-node"],
)
def test_stage_problems_are_insufficient_data(
    monkeypatch: pytest.MonkeyPatch, driver: MagicMock, error: Exception, problem: str
) -> None:
    _serve(monkeypatch, error)

    with pytest.raises(StageDataError) as caught:
        load_stage_for("step-b")

    assert caught.value.problems == [problem]
    assert caught.value.run_dir == Path("neo4j", "step-b")


def test_real_driver_fails_fast_when_nothing_listens(monkeypatch: pytest.MonkeyPatch) -> None:
    # No mock: a real driver against a closed local port must give up quickly
    # (the driver's defaults would retry for 30 s).
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:9")
    monkeypatch.setenv("NEO4J_USER", "neo4j")
    monkeypatch.setenv("NEO4J_PASSWORD", "unused")
    started = time.monotonic()

    with pytest.raises(ComparisonSourceUnavailable):
        load_stage_for("step-b")

    assert time.monotonic() - started < 10
