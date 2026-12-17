"""End to end: real step-05 / step-06 runs persisted into Neo4j and compared (#161).

Persists the cached runs of ``code-ingestion-pipeline/.cache/compare`` (see
``tests/test_stage_compare.py`` for how to create them) into an EMPTY,
disposable Neo4j, then checks that the Neo4j source builds the same StageData as
the saved runs and that ``POST /api/comparison`` answers with the same
comparison. The test refuses a database that already holds data and deletes
everything it wrote afterwards.

Start a server and run from backend/:
    docker run --rm -d --name amos-neo4j-161-e2e -p 127.0.0.1:17688:7687 \\
        -e NEO4J_AUTH=neo4j/change-this neo4j:2026.10.2
    NEO4J_QUERY_TEST_URI=bolt://localhost:17688 uv run pytest \\
        tests/integration/test_stage_comparison_neo4j.py -q
    docker stop amos-neo4j-161-e2e
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from neo4j import GraphDatabase

from app.comparison_source import load_stage_for
from app.main import app
from app.stage_compare import StageData, compare_stages, load_stage
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.application.graph_context import build_context_from_handoff_dir
from tests.test_stage_compare import COMPARE_CACHE, _single_run

AUTH = ("neo4j", "change-this")  # the documented auth of NEO4J_QUERY_TEST_URI servers
STAGES = ("step-05", "step-06")

pytestmark = pytest.mark.skipif(
    not os.environ.get("NEO4J_QUERY_TEST_URI"),
    reason=(
        "set NEO4J_QUERY_TEST_URI to an empty disposable Neo4j instance (auth neo4j/change-this)"
    ),
)


@pytest.fixture(scope="module")
def runs() -> dict[str, Path]:
    found = {stage: _single_run(stage) for stage in STAGES}
    missing = [stage for stage, run in found.items() if run is None]
    if missing:
        pytest.skip(f"no cached run for {missing} under {COMPARE_CACHE}")
    return {stage: run for stage, run in found.items() if run is not None}


@pytest.fixture(scope="module")
def persisted(runs: dict[str, Path]) -> Iterator[dict[str, Path]]:
    """Persist both runs as their stages; wipe the (formerly empty) database after."""
    uri = os.environ["NEO4J_QUERY_TEST_URI"]
    with GraphDatabase.driver(uri, auth=AUTH) as driver:
        driver.verify_connectivity()
        records, _, _ = driver.execute_query("MATCH (n) RETURN count(n) AS n", database_="neo4j")
        if records[0]["n"]:
            pytest.skip("NEO4J_QUERY_TEST_URI must point to an empty database; it holds data")
        try:
            writer = Neo4jPersistenceWriter(driver)
            for stage, run_dir in runs.items():
                handoff = read_relationship_handoff(run_dir)
                context = build_context_from_handoff_dir(
                    run_dir,
                    handoff,
                    project_id="legacy-example-stages",
                    stage_id=stage,
                    ordinal=int(stage.removeprefix("step-")),
                )
                writer.persist_handoff(handoff, context=context)
            yield runs
        finally:
            driver.execute_query("MATCH (n) DETACH DELETE n", database_="neo4j")


@pytest.fixture
def neo4j_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_URI", os.environ["NEO4J_QUERY_TEST_URI"])
    monkeypatch.setenv("NEO4J_USER", AUTH[0])
    monkeypatch.setenv("NEO4J_PASSWORD", AUTH[1])


def _comparable(data: StageData) -> dict[str, object]:
    """StageData without the source location; list orders depend on the source."""
    return {
        "stage": data.stage,
        "snapshot_id": data.snapshot_id,
        "members": data.members,
        "files": data.files,
        "symbols": {
            key: (
                info.record_type,
                info.kind,
                info.name,
                info.path,
                info.start_line,
                sorted(info.observation_ids),
                sorted(info.evidence),
            )
            for key, info in data.symbols.items()
        },
        "relationships": data.relationships,
        "relationship_evidence": {
            key: sorted(evidence) for key, evidence in data.relationship_evidence.items()
        },
        "unmapped_relationships": data.unmapped_relationships,
    }


@pytest.mark.parametrize("stage", STAGES)
def test_neo4j_stage_equals_the_saved_run(
    persisted: dict[str, Path], neo4j_env: None, stage: str
) -> None:
    saved = load_stage(persisted[stage])

    from_graph = load_stage_for(stage)

    assert from_graph.run_dir == Path("neo4j", stage)
    assert _comparable(from_graph) == _comparable(saved)


def test_api_compares_step_05_to_step_06_from_neo4j(
    persisted: dict[str, Path], neo4j_env: None
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/comparison", json={"earlierStage": "step-05", "laterStage": "step-06"}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "ready", body["problems"]
    statuses = {component["repoId"]: component["status"] for component in body["components"]}
    assert len(statuses) == 5
    assert statuses["legacy-example-catalog-service"] == "added"
    assert (len(body["symbols"]), len(body["relationships"]), len(body["files"])) == (298, 296, 65)

    # Same answer as comparing the saved runs, apart from the hidden run folders.
    expected = compare_stages(persisted["step-05"], persisted["step-06"]).model_dump(
        mode="json", by_alias=True, exclude={"earlier": {"run_dir"}, "later": {"run_dir"}}
    )
    assert body == expected
