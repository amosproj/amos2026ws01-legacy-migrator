"""``POST /api/comparison`` on hand-made stages served as if read from Neo4j (#161).

The comparison itself is covered in ``test_stage_compare.py`` and the Neo4j
source in ``test_comparison_source.py``; these tests check the HTTP contract:
stage selection, error codes and that no server details leak.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import AuthError, ServiceUnavailable

from app import comparison_source
from app.comparison_source import UNREACHABLE
from app.main import app
from migration_assistant.adapters.outbound.neo4j_stage_graph import (
    AmbiguousStage,
    StageGraph,
    StageNotLoaded,
)
from tests.test_comparison_source import stage_graph_from_run
from tests.test_stage_compare import _earlier, _later, _sha

STAGES = {"earlierStage": "step-a", "laterStage": "step-b"}


@dataclass
class FakeNeo4j:
    """Stands in for Neo4j: serves the run folders under ``root`` as stages."""

    root: Path
    connect: MagicMock = field(default_factory=MagicMock)  # replaces GraphDatabase.driver
    failures: dict[str, Exception] = field(default_factory=dict)  # stage -> error on read

    @property
    def driver(self) -> MagicMock:
        """The driver ``load_stage_for`` opens."""
        return self.connect.return_value.__enter__.return_value

    def load_stage_graph(self, driver: object, stage: str) -> StageGraph:
        if stage in self.failures:
            raise self.failures[stage]
        run_dir = self.root / stage / "run"
        if not run_dir.is_dir():
            raise StageNotLoaded(stage)
        return stage_graph_from_run(run_dir)


@pytest.fixture(autouse=True)
def neo4j(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeNeo4j:
    """Neo4j settings plus a fake graph that holds the run folders under tmp_path."""
    for name in ("LLM_BASE_URL", "LLM_NAME", "LLM_API_KEY", "GRAPH_RUN_DIR", "SOURCE_LOAD_RESULT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEO4J_URI", "bolt://graph.internal:7687")
    monkeypatch.setenv("NEO4J_USER", "reader")
    monkeypatch.setenv("NEO4J_PASSWORD", "secret-password")
    fake = FakeNeo4j(tmp_path)
    monkeypatch.setattr(comparison_source.GraphDatabase, "driver", fake.connect)
    monkeypatch.setattr(comparison_source, "load_stage_graph", fake.load_stage_graph)
    return fake


# Server details that must never reach a client.
SERVER_DETAILS = ("graph.internal", "7687", "bolt://", "reader", "secret-password")


def _assert_no_server_details(text: str) -> None:
    leaked = [detail for detail in SERVER_DETAILS if detail in text]
    assert leaked == [], f"response leaks {leaked}"


def _post(body: dict[str, str]):
    with TestClient(app) as client:
        return client.post("/api/comparison", json=body)


def test_ready_comparison_identifies_stages_without_local_paths(tmp_path: Path) -> None:
    _earlier(tmp_path)
    _later(tmp_path)

    response = _post(STAGES)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "ready"
    assert body["problems"] == []
    assert body["earlier"] == {"stage": "step-a", "snapshotId": _sha("snapshot-step-a")}
    assert body["later"] == {"stage": "step-b", "snapshotId": _sha("snapshot-step-b")}
    statuses = {component["repoId"]: component["status"] for component in body["components"]}
    assert statuses == {
        "alpha": "modified",
        "beta": "unchanged",
        "delta": "added",
        "gamma": "removed",
    }
    assert str(tmp_path) not in response.text
    assert "neo4j" not in response.text.lower()
    _assert_no_server_details(response.text)


def test_stage_not_loaded_in_the_graph_is_insufficient_data(tmp_path: Path) -> None:
    _earlier(tmp_path)

    response = _post(STAGES)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "insufficient_data"
    assert body["problems"] == ["step-b: stage is not loaded in the graph"]
    assert body["earlier"] == {"stage": "step-a", "snapshotId": None}
    assert body["later"] == {"stage": "step-b", "snapshotId": None}
    assert body["components"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"earlierStage": "step-a", "laterStage": "step-a"},
        {"earlierStage": "", "laterStage": "step-b"},
        {"earlierStage": "step-a", "laterStage": "   "},
        {"earlierStage": "step-a", "laterStage": "../step-b"},
        {"earlierStage": "step-a"},
    ],
    ids=["same-stage", "empty", "blank", "path", "missing"],
)
def test_invalid_stage_selection_is_rejected(tmp_path: Path, body: dict[str, str]) -> None:
    _earlier(tmp_path)
    _later(tmp_path)

    assert _post(body).status_code == 422


@pytest.mark.parametrize("missing", ["NEO4J_USER", "NEO4J_PASSWORD"])
def test_missing_neo4j_credentials_are_service_unavailable(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.delenv(missing)

    response = _post(STAGES)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Stage comparison is not configured. Set NEO4J_USER and NEO4J_PASSWORD."
    }
    _assert_no_server_details(response.text)


def test_both_stages_missing_lists_both_problems() -> None:
    body = _post(STAGES).json()

    assert body["state"] == "insufficient_data"
    assert body["problems"] == [
        "step-a: stage is not loaded in the graph",
        "step-b: stage is not loaded in the graph",
    ]


def test_ambiguous_stage_is_insufficient_data(tmp_path: Path, neo4j: FakeNeo4j) -> None:
    _earlier(tmp_path)
    _later(tmp_path)
    neo4j.failures["step-b"] = AmbiguousStage("step-b", ["snap-1", "snap-2"])

    body = _post(STAGES).json()

    assert body["state"] == "insufficient_data"
    assert body["problems"] == [
        "step-b: stage selects 2 snapshots and the newest run cannot be decided"
    ]
    assert body["components"] == []


@pytest.mark.parametrize(
    "error",
    [KeyError("record_type"), ValueError("1 validation error for SymbolObservationFact")],
    ids=["unknown-record-type", "invalid-fact"],
)
def test_invalid_stored_data_is_insufficient_data_without_details(
    tmp_path: Path, neo4j: FakeNeo4j, error: Exception
) -> None:
    _earlier(tmp_path)
    _later(tmp_path)
    neo4j.failures["step-b"] = error

    response = _post(STAGES)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "insufficient_data"
    assert body["problems"] == ["step-b: stored graph data is not valid"]
    assert str(error.args[0]) not in response.text


def test_stage_with_inconsistent_files_lists_the_problem(tmp_path: Path) -> None:
    _earlier(tmp_path)
    later = _later(tmp_path)
    (later / "sources.jsonl").write_text("", encoding="utf-8")  # the graph holds no File nodes

    body = _post(STAGES).json()

    assert body["state"] == "insufficient_data"
    assert body["problems"][:3] == [
        "step-b: the graph has no files for component alpha",
        "step-b: the graph has no files for component beta",
        "step-b: the graph has no files for component delta",
    ]


@pytest.mark.parametrize(
    "error",
    [
        ServiceUnavailable(
            "Couldn't connect to graph.internal:7687 (resolved to ('10.0.0.5:7687',))"
        ),
        AuthError("The client is unauthorized due to authentication failure for user reader."),
    ],
    ids=["unreachable", "wrong-credentials"],
)
def test_unreachable_or_refusing_neo4j_is_service_unavailable_without_details(
    neo4j: FakeNeo4j, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    neo4j.driver.verify_connectivity.side_effect = error

    with caplog.at_level(logging.WARNING, logger="app.comparison_source"):
        response = _post(STAGES)

    assert response.status_code == 503
    assert response.json() == {"detail": UNREACHABLE}
    _assert_no_server_details(response.text)
    # The details go to the server log instead, but never the password.
    assert str(error) in caplog.text
    assert "secret-password" not in caplog.text


def test_connection_lost_during_the_read_is_service_unavailable(
    tmp_path: Path, neo4j: FakeNeo4j
) -> None:
    _earlier(tmp_path)
    _later(tmp_path)
    neo4j.failures["step-b"] = ServiceUnavailable("Failed to read from graph.internal:7687")

    response = _post(STAGES)

    assert response.status_code == 503
    assert response.json() == {"detail": UNREACHABLE}
    _assert_no_server_details(response.text)


def test_openapi_does_not_require_run_dir() -> None:
    stage_ref = app.openapi()["components"]["schemas"]["StageRef"]
    assert "runDir" not in stage_ref.get("required", [])
