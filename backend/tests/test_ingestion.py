"""Tests for on-demand stage ingestion (ticket #158)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from app import ingestion, main
from app.ingestion import (
    IngestionAlreadyRunning,
    IngestionJob,
    IngestionOutcome,
    IngestionService,
    IngestionStatus,
    StageListUnavailable,
    UnknownStageError,
    create_ingestion_runner,
    list_stage_tags,
)
from app.llm import MockLlmProvider
from app.main import app
from app.source_runs import load_published_source_run, publish_source_run
from migration_assistant import api as migration_api
from migration_assistant.adapters.outbound.relationship_handoff import (
    read_relationship_handoff,
)
from migration_assistant.domain.checkout import CheckoutTimeoutError
from migration_assistant.domain.reference_source import ReferenceSourceConfig

HANDOFF = Path(__file__).parent / "fixtures" / "catalog-step-06-handoff"


def _wait_for_status(
    service: IngestionService,
    status: IngestionStatus,
    timeout: float = 5.0,
) -> IngestionJob:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = service.status()
        if job.status == status:
            return job
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {status}: {service.status()}")


def _outcome(step_id: str = "step-06") -> IngestionOutcome:
    return IngestionOutcome(
        step_id=step_id,
        snapshot_id="a" * 64,
        entity_count=754,
        relationship_count=1890,
    )


def test_start_runs_job_and_reports_success() -> None:
    release = threading.Event()
    seen: list[str] = []

    def runner(step_id: str, progress) -> IngestionOutcome:
        seen.append(step_id)
        progress("working")
        release.wait(timeout=5)
        return _outcome(step_id)

    service = IngestionService(runner=runner, list_stages=lambda: ["step-05", "step-06"])

    job = service.start("step-06")
    assert job.status == IngestionStatus.RUNNING
    assert job.step_id == "step-06"
    assert job.started_at is not None

    release.set()
    finished = _wait_for_status(service, IngestionStatus.SUCCESS)

    assert seen == ["step-06"]
    assert finished.snapshot_id == "a" * 64
    assert finished.entity_count == 754
    assert finished.relationship_count == 1890
    assert finished.finished_at is not None
    assert finished.error is None


def test_start_rejects_unknown_stage() -> None:
    service = IngestionService(
        runner=lambda step, progress: _outcome(), list_stages=lambda: ["step-06"]
    )

    with pytest.raises(UnknownStageError):
        service.start("step-99")

    assert service.status().status == IngestionStatus.IDLE


def test_start_rejects_concurrent_run() -> None:
    release = threading.Event()

    def runner(step_id: str, progress) -> IngestionOutcome:
        release.wait(timeout=5)
        return _outcome(step_id)

    service = IngestionService(runner=runner, list_stages=lambda: ["step-05", "step-06"])
    service.start("step-06")
    try:
        with pytest.raises(IngestionAlreadyRunning):
            service.start("step-05")
    finally:
        release.set()
    _wait_for_status(service, IngestionStatus.SUCCESS)


def test_failed_run_reports_error_and_allows_retry() -> None:
    calls = []

    def runner(step_id: str, progress) -> IngestionOutcome:
        calls.append(step_id)
        if len(calls) == 1:
            raise CheckoutTimeoutError("Git submodule update timed out after 120 seconds.")
        return _outcome(step_id)

    service = IngestionService(runner=runner, list_stages=lambda: ["step-06"])
    service.start("step-06")
    failed = _wait_for_status(service, IngestionStatus.FAILED)

    assert failed.error == "Git submodule update timed out after 120 seconds."
    assert failed.finished_at is not None

    service.start("step-06")
    assert _wait_for_status(service, IngestionStatus.SUCCESS).snapshot_id == "a" * 64


def test_stage_list_is_cached_until_success() -> None:
    calls = []

    def list_stages() -> list[str]:
        calls.append(1)
        return ["step-06"]

    service = IngestionService(
        runner=lambda step, progress: _outcome(step), list_stages=list_stages
    )
    assert service.stages() == ["step-06"]
    assert service.stages() == ["step-06"]
    assert len(calls) == 1

    service.start("step-06")
    _wait_for_status(service, IngestionStatus.SUCCESS)
    assert service.stages() == ["step-06"]
    assert len(calls) == 2


def test_list_stage_tags_reads_step_tags(tmp_path: Path) -> None:
    repo = tmp_path / "umbrella"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (repo / "stage.json").write_text("{}", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-q", "-m", "init")
    for tag in ("step-00", "step-06", "step-10", "other-tag"):
        git("tag", tag)

    assert list_stage_tags(str(repo)) == ["step-00", "step-06", "step-10"]


def test_list_stage_tags_reports_unavailable_source(tmp_path: Path) -> None:
    with pytest.raises(StageListUnavailable):
        list_stage_tags(str(tmp_path / "missing"))


def test_list_stage_tags_names_missing_ssh_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose mounts /dev/null when no agent socket was configured."""
    monkeypatch.setenv("SSH_AUTH_SOCK", "/dev/null")

    with pytest.raises(StageListUnavailable, match="No SSH agent"):
        list_stage_tags("ssh://git@github.com/legacy-modernization-example/legacy-example-stages")


def test_chat_works_before_first_run_is_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dev stack sets GRAPH_RUN_DIR without a startup preload."""
    monkeypatch.setenv("GRAPH_RUN_DIR", str(tmp_path / "current"))
    monkeypatch.setattr(main, "create_llm_provider", MockLlmProvider)

    with TestClient(app) as test_client:
        response = test_client.post("/api/chat", json={"query": "Which services exist?"})

    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert not [event for event in events if event["type"] == "error"]
    assert any(event["type"] == "content" for event in events)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _install_service(client: TestClient, service: IngestionService) -> None:
    app.state.ingestion_service = service


def test_api_lists_stages(client: TestClient) -> None:
    _install_service(
        client,
        IngestionService(
            runner=lambda step, progress: _outcome(), list_stages=lambda: ["step-05", "step-06"]
        ),
    )

    response = client.get("/api/ingestion/stages")

    assert response.status_code == 200
    assert response.json() == {"stages": ["step-05", "step-06"]}


def test_api_reports_stage_list_failure(client: TestClient) -> None:
    def fail() -> list[str]:
        raise StageListUnavailable("no access")

    _install_service(
        client, IngestionService(runner=lambda step, progress: _outcome(), list_stages=fail)
    )

    response = client.get("/api/ingestion/stages")

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "stage_list_unavailable"


def test_api_starts_ingestion_and_polls_status(client: TestClient) -> None:
    release = threading.Event()

    def runner(step_id: str, progress) -> IngestionOutcome:
        release.wait(timeout=5)
        return _outcome(step_id)

    service = IngestionService(runner=runner, list_stages=lambda: ["step-06"])
    _install_service(client, service)

    started = client.post("/api/ingestion", json={"stepId": "step-06"})
    assert started.status_code == 202
    assert started.json()["status"] == "running"
    assert started.json()["stepId"] == "step-06"

    release.set()
    finished = _wait_for_status(service, IngestionStatus.SUCCESS)
    polled = client.get("/api/ingestion")

    assert polled.status_code == 200
    body = polled.json()
    assert body["status"] == "success"
    assert body["stepId"] == "step-06"
    assert body["snapshotId"] == "a" * 64
    assert body["entityCount"] == 754
    assert body["relationshipCount"] == 1890
    assert body["startedAt"] is not None
    assert body["finishedAt"] is not None
    assert finished.status == IngestionStatus.SUCCESS


def test_api_rejects_unknown_stage(client: TestClient) -> None:
    _install_service(
        client,
        IngestionService(runner=lambda step, progress: _outcome(), list_stages=lambda: ["step-06"]),
    )

    response = client.post("/api/ingestion", json={"stepId": "step-99"})

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "unknown_stage"


def test_api_rejects_invalid_stage_id(client: TestClient) -> None:
    response = client.post("/api/ingestion", json={"stepId": "../etc"})

    assert response.status_code == 422


def test_api_reports_conflict_while_running(client: TestClient) -> None:
    release = threading.Event()

    def runner(step_id: str, progress) -> IngestionOutcome:
        release.wait(timeout=5)
        return _outcome(step_id)

    service = IngestionService(runner=runner, list_stages=lambda: ["step-05", "step-06"])
    _install_service(client, service)
    client.post("/api/ingestion", json={"stepId": "step-06"})
    try:
        conflict = client.post("/api/ingestion", json={"stepId": "step-05"})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "ingestion_running"
    finally:
        release.set()
    _wait_for_status(service, IngestionStatus.SUCCESS)


def test_api_reports_failed_run(client: TestClient) -> None:
    def runner(step_id: str, progress) -> IngestionOutcome:
        raise RuntimeError("Neo4j is unavailable")

    service = IngestionService(runner=runner, list_stages=lambda: ["step-06"])
    _install_service(client, service)

    client.post("/api/ingestion", json={"stepId": "step-06"})
    _wait_for_status(service, IngestionStatus.FAILED)
    body = client.get("/api/ingestion").json()

    assert body["status"] == "failed"
    assert body["error"] == "Neo4j is unavailable"


def test_api_status_is_idle_before_any_run(client: TestClient) -> None:
    _install_service(
        client,
        IngestionService(runner=lambda step, progress: _outcome(), list_stages=lambda: ["step-06"]),
    )

    body = client.get("/api/ingestion").json()

    assert body == {
        "status": "idle",
        "stepId": None,
        "snapshotId": None,
        "entityCount": None,
        "relationshipCount": None,
        "error": None,
        "startedAt": None,
        "finishedAt": None,
    }


def test_chat_keeps_selected_stage_after_another_stage_is_ingested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_pipeline: list[ReferenceSourceConfig]
) -> None:
    run_dir = tmp_path / "run"
    publish_source_run(run_dir, "step-06", HANDOFF)
    monkeypatch.setenv("GRAPH_RUN_DIR", str(run_dir))
    monkeypatch.setattr(
        migration_api,
        "load_snapshot",
        lambda _snapshot_id, **kwargs: read_relationship_handoff(HANDOFF),
    )
    monkeypatch.setattr(main, "create_llm_provider", MockLlmProvider)

    with TestClient(app) as test_client:
        service = IngestionService(
            runner=create_ingestion_runner(
                config_path=_write_reference_config(tmp_path),
                output_dir=tmp_path / "out",
                graph_run_dir=run_dir,
            ),
            list_stages=lambda: ["step-05", "step-06"],
        )
        _install_service(test_client, service)
        started = test_client.post("/api/ingestion", json={"stepId": "step-05"})
        assert started.status_code == 202
        _wait_for_status(service, IngestionStatus.SUCCESS)

        assert fake_pipeline[0].stage == "step-05"
        assert load_published_source_run(run_dir, "step-05") is not None
        response = test_client.post(
            "/api/chat",
            json={
                "query": (
                    "Where are the Product and Category endpoints implemented "
                    "in the Catalog service?"
                ),
                "step_id": "step-06",
            },
        )

        events = [json.loads(line) for line in response.text.splitlines()]
        evidence = json.loads(
            next(event["text"] for event in events if event["type"] == "evidence")
        )
        product = next(
            item for item in evidence if item["position"]["path"].endswith("ProductResource.java")
        )
        assert product["position"]["stage"] == "step-06"
        source = test_client.post("/api/source-fragment", json=product["position"])
        assert source.status_code == 200
        assert source.json()["githubUrl"] == product["githubUrl"]
        assert source.json()["fragment"] == product["fragment"]


def _write_reference_config(tmp_path: Path) -> Path:
    path = tmp_path / "reference-source.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "source": "ssh://git@github.com/legacy-modernization-example/legacy-example-stages",
                "public_url": "https://github.com/legacy-modernization-example",
                "stage": "step-00",
                "components": ["monolith"],
                "workspace": str(tmp_path / "workspace"),
                "include": [".java"],
                "exclude": [],
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def fake_pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[ReferenceSourceConfig]:
    """Replace the pipeline with one run folder holding the two publishable files."""
    calls: list[ReferenceSourceConfig] = []

    def fake_ingest_step(config, output, *, progress=None, **_):
        calls.append(config)
        run = output / f"run-{len(calls)}"
        run.mkdir(parents=True)
        identity = (HANDOFF / "snapshot-identity.json").read_text(encoding="utf-8")
        rows = (HANDOFF / "sources.jsonl").read_text(encoding="utf-8")
        (run / "snapshot-identity.json").write_text(identity, encoding="utf-8")
        (run / "sources.jsonl").write_text(
            rows.replace('"stage":"step-06"', f'"stage":"{config.stage}"'),
            encoding="utf-8",
        )
        return SimpleNamespace(
            run_directory=run, snapshot_id="a" * 64, entity_count=1, relationship_count=2
        )

    monkeypatch.setattr(ingestion, "ingest_step", fake_ingest_step)
    return calls


def test_runner_without_graph_run_dir_writes_nothing_to_working_directory(
    fake_pipeline: list[ReferenceSourceConfig], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)
    runner = create_ingestion_runner(
        config_path=_write_reference_config(tmp_path), output_dir=tmp_path / "out"
    )

    outcome = runner("step-06", lambda message: None)

    assert outcome.snapshot_id == "a" * 64
    assert fake_pipeline[0].stage == "step-06"
    assert fake_pipeline[0].components == []
    assert list(work.iterdir()) == []


def test_failed_publication_preserves_previous_snapshot_and_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "current"
    publish_source_run(destination, "step-06", HANDOFF)
    previous = load_published_source_run(destination, "step-06")
    assert previous is not None

    next_run = tmp_path / "next"
    next_run.mkdir()
    (next_run / "snapshot-identity.json").write_text(
        previous[1].model_copy(update={"snapshot_id": "b" * 64}).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match=r"sources\.jsonl"):
        publish_source_run(destination, "step-06", next_run)
    (next_run / "sources.jsonl").write_bytes((HANDOFF / "sources.jsonl").read_bytes())

    def deny_publish(self, target):
        raise PermissionError("could not replace stage pointer")

    with monkeypatch.context() as failed:
        failed.setattr(Path, "replace", deny_publish)
        with pytest.raises(PermissionError, match="stage pointer"):
            publish_source_run(destination, "step-06", next_run)

    recovered = load_published_source_run(destination, "step-06")
    assert recovered is not None
    assert recovered[1].snapshot_id == previous[1].snapshot_id
    assert recovered[0].revisions_for_stage("step-06") == previous[0].revisions_for_stage("step-06")

    publish_source_run(destination, "step-06", next_run)
    latest = load_published_source_run(destination, "step-06")
    assert latest is not None
    assert latest[1].snapshot_id == "b" * 64
