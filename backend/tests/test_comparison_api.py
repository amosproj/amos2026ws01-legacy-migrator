"""``POST /api/comparison`` on hand-made run folders under ``COMPARISON_RUNS_DIR`` (#161).

The comparison itself is covered in ``test_stage_compare.py``; these tests check
the HTTP contract: stage selection, error codes and that no local paths leak.
"""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.test_stage_compare import _earlier, _later, _sha

STAGES = {"earlierStage": "step-a", "laterStage": "step-b"}


@pytest.fixture(autouse=True)
def _api_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("LLM_BASE_URL", "LLM_NAME", "LLM_API_KEY", "GRAPH_RUN_DIR", "SOURCE_LOAD_RESULT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COMPARISON_RUNS_DIR", str(tmp_path))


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


def test_newest_run_folder_of_a_stage_is_used(tmp_path: Path) -> None:
    _earlier(tmp_path)
    _later(tmp_path)  # written to step-b/run
    (tmp_path / "step-b" / "20260101T000000Z-older").mkdir()  # sorts before "run", ignored

    assert _post(STAGES).json()["state"] == "ready"


@pytest.mark.parametrize(
    ("break_later", "problem"),
    [
        (lambda later: shutil.rmtree(later.parent), "step-b: no analyzed run for this stage"),
        (lambda later: (later / "entities.jsonl").unlink(), "step-b: missing entities.jsonl"),
    ],
    ids=["no-run", "missing-file"],
)
def test_missing_or_broken_run_is_insufficient_data(
    tmp_path: Path, break_later, problem: str
) -> None:
    _earlier(tmp_path)
    break_later(_later(tmp_path))

    response = _post(STAGES)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "insufficient_data"
    assert body["problems"] == [problem]
    assert body["earlier"] == {"stage": "step-a", "snapshotId": None}
    assert body["later"] == {"stage": "step-b", "snapshotId": None}
    assert body["components"] == []
    assert str(tmp_path) not in response.text


def test_run_filed_under_the_wrong_stage_is_insufficient_data(tmp_path: Path) -> None:
    _earlier(tmp_path)
    shutil.copytree(_later(tmp_path).parent, tmp_path / "step-c")

    body = _post({"earlierStage": "step-a", "laterStage": "step-c"}).json()

    assert body["state"] == "insufficient_data"
    assert body["problems"] == ["step-c: run holds stage step-b, not step-c"]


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


def test_unset_runs_dir_is_service_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COMPARISON_RUNS_DIR")

    response = _post(STAGES)

    assert response.status_code == 503
    assert "Set COMPARISON_RUNS_DIR" in response.json()["detail"]


def test_missing_runs_dir_is_service_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("COMPARISON_RUNS_DIR", str(tmp_path / "absent"))

    response = _post(STAGES)

    assert response.status_code == 503
    assert str(tmp_path) not in response.text


def test_openapi_does_not_require_run_dir() -> None:
    stage_ref = app.openapi()["components"]["schemas"]["StageRef"]
    assert "runDir" not in stage_ref.get("required", [])
