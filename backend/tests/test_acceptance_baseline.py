"""Repeatable acceptance-test baseline for migration-status questions (issue #31)."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.llm import MockLlmProvider
from app.symbol_query import load_symbol_records
from shared_contracts.records import SymbolObservationFact
from shared_contracts.snapshot_identity import compute_snapshot_identity

FIXTURES = Path(__file__).parent / "fixtures"
CATALOGUE_PATH = FIXTURES / "acceptance_baseline_catalogue.json"
ENTITIES_FIXTURE = FIXTURES / "catalog-service-step-06-entities.jsonl"
SOURCES_FIXTURE = FIXTURES / "catalog-service-step-06-sources.jsonl"


def _load_catalogue() -> dict:
    return json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))


def _parse_ndjson(body: str) -> list[dict]:
    return [json.loads(line) for line in body.splitlines() if line.strip()]


@pytest.fixture
def step06_graph_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stage a self-contained step-06 graph run backed by the recorded JSONL fixtures."""
    records = load_symbol_records(ENTITIES_FIXTURE)
    entities_by_id = {
        record.record_id: SymbolObservationFact.model_validate(
            {
                **record.payload.model_dump(by_alias=True, exclude={"extractor"}),
                "recordId": record.record_id,
                "snapshotId": record.snapshot_id,
            }
        )
        for record in records
    }
    commit_sha = next(
        record.payload.source_span.commit_sha
        for record in records
        if record.record_type == "SymbolObservation"
    )
    repo_id = "legacy-example-catalog-service"
    snapshot = compute_snapshot_identity(
        {repo_id: commit_sha}, [{"name": "graphify", "version": "0.9.100"}], {}
    )
    (tmp_path / "snapshot-identity.json").write_text(
        snapshot.model_dump_json(by_alias=True), encoding="utf-8"
    )
    shutil.copyfile(SOURCES_FIXTURE, tmp_path / "sources.jsonl")
    monkeypatch.setenv("GRAPH_RUN_DIR", str(tmp_path))

    # Provide persisted snapshot facts from the step-06 fixture without requiring Neo4j.
    import migration_assistant.api as ingestion_api

    monkeypatch.setattr(
        ingestion_api,
        "load_snapshot",
        lambda _snapshot_id, **kwargs: SimpleNamespace(all_entities=entities_by_id),
    )
    return tmp_path


def test_acceptance_catalogue_covers_required_questions_and_evidence() -> None:
    catalogue = _load_catalogue()
    baseline_stage = catalogue["referenceSystem"]["baselineStage"]
    comparison_stage = catalogue["referenceSystem"]["comparisonStage"]
    questions = catalogue["questions"]

    assert baseline_stage == "step-06"
    assert comparison_stage == "step-05"
    assert len(questions) >= 6

    executable_count = 0
    for item in questions:
        assert item["id"]
        assert item["question"]
        assert item["requiredInformation"]
        assert baseline_stage in item["expectedAnswers"]
        assert comparison_stage in item["expectedAnswers"]
        assert item["expectedAnswers"][baseline_stage]["summary"]
        assert item["expectedAnswers"][baseline_stage]["keyFacts"]
        assert item["expectedEvidence"]
        if item["executableInPrototype"]:
            executable_count += 1

    assert executable_count >= 1
    assert len(catalogue["stageComparisonScenarios"]) >= 1


def test_executable_acceptance_question_at_q3_step06(
    step06_graph_run: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute AT-Q3 end-to-end against step-06 graph facts and pinned source fragments."""
    catalogue = _load_catalogue()
    at_q3 = next(q for q in catalogue["questions"] if q["id"] == "AT-Q3")

    provider = MockLlmProvider()
    complete = AsyncMock(return_value=at_q3["expectedAnswers"]["step-06"]["summary"])
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={"query": at_q3["question"], "step_id": "step-06"},
        )

    assert response.status_code == 200
    events = _parse_ndjson(response.text)
    assert [event["type"] for event in events] == ["sources", "evidence", "content"]

    evidence = json.loads(events[1]["text"])
    expected_evidence = at_q3["expectedEvidence"]
    assert len(evidence) == len(expected_evidence)

    evidence_by_path = {item["position"]["path"]: item for item in evidence}
    for expected in expected_evidence:
        actual = evidence_by_path[expected["path"]]
        assert actual["position"]["stage"] == "step-06"
        assert actual["position"]["repoId"] == expected["repoId"]
        assert actual["position"]["commitSha"] == expected["commitSha"]
        assert actual["position"]["startLine"] == expected["startLine"]
        assert actual["position"]["endLine"] == expected["endLine"]
        assert actual["fragment"] == expected["expectedFragment"]
        assert actual["githubUrl"].endswith(
            f"/{expected['path']}#L{expected['startLine']}-L{expected['endLine']}"
        )

    content = "".join(event["text"] for event in events if event["type"] == "content")
    assert "CategoryResource.java" in content
    assert "ProductResource.java" in content


def test_stage_comparison_scenario_step05_vs_step06(
    step06_graph_run: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compare AT-Q3 across step-05 (pre-extraction) and step-06 (Catalog extracted)."""
    catalogue = _load_catalogue()
    scenario = next(
        item
        for item in catalogue["stageComparisonScenarios"]
        if item["id"] == "CMP-STEP05-TO-STEP06-CATALOG"
    )

    provider = MockLlmProvider()
    monkeypatch.setattr(provider, "complete", AsyncMock(return_value="Catalog extracted."))
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        res_step05 = client.post(
            "/api/chat",
            json={"query": scenario["question"], "step_id": scenario["fromStage"]},
        )
        res_step06 = client.post(
            "/api/chat",
            json={"query": scenario["question"], "step_id": scenario["toStage"]},
        )

    events_05 = _parse_ndjson(res_step05.text)
    assert [event["type"] for event in events_05] == ["sources", "error"]
    assert events_05[-1]["code"] == "stage_not_loaded"

    events_06 = _parse_ndjson(res_step06.text)
    assert [event["type"] for event in events_06] == ["sources", "evidence", "content"]
    evidence_06 = json.loads(events_06[1]["text"])
    assert len(evidence_06) == scenario["expectedDelta"]["expectedEvidenceCount"]
    found_symbols = {Path(item["position"]["path"]).stem for item in evidence_06}
    assert found_symbols == set(scenario["expectedDelta"]["addedSymbols"])
