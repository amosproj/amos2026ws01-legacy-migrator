"""``POST /api/comparison`` on hand-made stages served as if read from Neo4j (#161).

The comparison itself is covered in ``test_stage_compare.py`` and the Neo4j
source in ``test_comparison_source.py``; these tests check the HTTP contract:
stage selection, error codes and that no server details leak.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import comparison_source
from app.main import app
from migration_assistant.adapters.outbound.neo4j_stage_graph import StageGraph, StageNotLoaded
from tests.test_comparison_source import stage_graph_from_run
from tests.test_stage_compare import _earlier, _later, _sha

STAGES = {"earlierStage": "step-a", "laterStage": "step-b"}


@pytest.fixture(autouse=True)
def _api_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Neo4j settings plus a fake graph that holds the run folders under tmp_path."""
    for name in ("LLM_BASE_URL", "LLM_NAME", "LLM_API_KEY", "GRAPH_RUN_DIR", "SOURCE_LOAD_RESULT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEO4J_URI", "bolt://graph.internal:7687")
    monkeypatch.setenv("NEO4J_USER", "reader")
    monkeypatch.setenv("NEO4J_PASSWORD", "secret-password")
    monkeypatch.setattr(comparison_source.GraphDatabase, "driver", MagicMock())

    def load_stage_graph(driver: object, stage: str) -> StageGraph:
        run_dir = tmp_path / stage / "run"
        if not run_dir.is_dir():
            raise StageNotLoaded(stage)
        return stage_graph_from_run(run_dir)

    monkeypatch.setattr(comparison_source, "load_stage_graph", load_stage_graph)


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
    assert "Set NEO4J_USER and NEO4J_PASSWORD" in response.json()["detail"]


def test_openapi_does_not_require_run_dir() -> None:
    stage_ref = app.openapi()["components"]["schemas"]["StageRef"]
    assert "runDir" not in stage_ref.get("required", [])
