"""Neo4j-backed Catalog handoff and chat integration tests."""

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from neo4j import GraphDatabase

from app import main
from app.llm import MockLlmProvider
from app.source_loader_adapter import LoaderFragmentFetcher
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.api import (
    associate_snapshot_context,
    load_snapshot,
    load_snapshot_context,
    persist_handoff,
)
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    SnapshotIdentity,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures/catalog-step-06-handoff"
REPOSITORY = "legacy-example-catalog-service"
STEP = "step-06"
COMMIT_SHA = "474422cf156eb9bcce4267578b089a15edcc3733"
QUESTION = "Where are the Product and Category endpoints implemented in the Catalog service?"
ROUTE_SPANS = {"CategoryResource": (17, 49), "ProductResource": (28, 100)}
NEO4J_REQUIRED = pytest.mark.skipif(
    not os.environ.get("NEO4J_QUERY_TEST_URI"),
    reason=(
        "set NEO4J_QUERY_TEST_URI to a disposable Neo4j instance (auth neo4j/change-this) "
        "or run `uv run --locked python scripts/verify_catalog_neo4j.py` from backend/"
    ),
)


def test_catalog_handoff_fixture_is_self_consistent() -> None:
    identity = SnapshotIdentity.model_validate_json(
        (FIXTURE_DIR / "snapshot-identity.json").read_text(encoding="utf-8")
    )
    assert [(member.repo_id, member.commit_sha) for member in identity.source_members] == [
        (REPOSITORY, COMMIT_SHA)
    ]

    handoff = read_relationship_handoff(FIXTURE_DIR)
    assert handoff.issues == ()
    assert handoff.snapshot_id == identity.snapshot_id
    assert handoff.entity_count > 0
    assert handoff.relationship_count > 0

    for entity in handoff.all_entities.values():
        assert entity.snapshot_id == identity.snapshot_id
        if isinstance(entity, SymbolObservationFact):
            assert entity.repo_id == REPOSITORY
            assert entity.source_span.commit_sha == COMMIT_SHA
        elif isinstance(entity, UnresolvedSymbolObservationFact):
            assert entity.repo_id == REPOSITORY

    for relationship in handoff.all_relationships.values():
        assert relationship.snapshot_id == identity.snapshot_id
        if relationship.source_span is not None:
            assert relationship.source_span.commit_sha == COMMIT_SHA

    fetcher = LoaderFragmentFetcher.from_export(FIXTURE_DIR / "sources.jsonl")
    assert fetcher.revisions_for_stage(STEP) == {REPOSITORY: COMMIT_SHA}

    route_classes = {
        entity.name: entity
        for entity in handoff.all_entities.values()
        if isinstance(entity, SymbolObservationFact)
        and entity.kind == "class"
        and entity.name in ROUTE_SPANS
    }
    assert set(route_classes) == set(ROUTE_SPANS)
    for name, (start_line, end_line) in ROUTE_SPANS.items():
        span = route_classes[name].source_span
        assert span.path == f"src/main/java/com/ibm/catalog/{name}.java"
        assert (span.start_line, span.end_line) == (start_line, end_line)


@pytest.fixture
def persisted_catalog_handoff(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[RelationshipHandoffResult]:
    uri = os.environ["NEO4J_QUERY_TEST_URI"]
    monkeypatch.setenv("NEO4J_URI", uri)
    for var in ("LLM_BASE_URL", "LLM_NAME", "LLM_API_KEY", "LLM_EXTRA_BODY", "SOURCE_LOAD_RESULT"):
        monkeypatch.delenv(var, raising=False)

    handoff = persist_handoff(FIXTURE_DIR)
    try:
        assert handoff.issues == ()
        yield handoff
    finally:
        with GraphDatabase.driver(uri, auth=("neo4j", "change-this")) as driver:
            driver.execute_query(
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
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
                snapshot_id=handoff.snapshot_id,
                database_="neo4j",
            )
            driver.execute_query(
                "MATCH (n:Observation {snapshot_id: $snapshot_id}) DETACH DELETE n",
                snapshot_id=handoff.snapshot_id,
                database_="neo4j",
            )


@NEO4J_REQUIRED
def test_chat_returns_catalog_route_citations_and_passes_excerpts_to_provider(
    persisted_catalog_handoff: RelationshipHandoffResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAPH_RUN_DIR", str(FIXTURE_DIR))
    provider = MockLlmProvider()
    complete = AsyncMock(
        return_value=(
            "The Product and Category endpoints are in ProductResource.java and "
            "CategoryResource.java."
        )
    )
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"query": QUESTION, "step_id": STEP})

    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["type"] for event in events] == ["sources", "evidence", "content"]
    evidence = json.loads(events[1]["text"])
    assert len(evidence) == len(ROUTE_SPANS)

    seen_names: set[str] = set()
    for item in evidence:
        position = item["position"]
        name = Path(position["path"]).stem
        assert name in ROUTE_SPANS
        seen_names.add(name)
        start_line, end_line = ROUTE_SPANS[name]
        expected_path = f"src/main/java/com/ibm/catalog/{name}.java"
        assert position["stage"] == STEP
        assert position["repoId"] == REPOSITORY
        assert position["commitSha"] == COMMIT_SHA
        assert position["path"] == expected_path
        assert position["startLine"] == start_line
        assert position["endLine"] == end_line
        assert item["githubUrl"] == (
            f"https://github.com/legacy-modernization-example/{REPOSITORY}/blob/"
            f"{COMMIT_SHA}/{expected_path}#L{start_line}-L{end_line}"
        )
        route = name.removesuffix("Resource")
        lines = item["fragment"].splitlines()
        assert len(lines) == end_line - start_line + 1
        assert lines[0] == f'@Path("/CustomerOrderServicesWeb/jaxrs/{route}")'
        assert lines[-1] == "}"
    assert seen_names == set(ROUTE_SPANS)

    complete.assert_awaited_once()
    model_call = complete.await_args
    assert model_call is not None
    assert json.loads(model_call.args[0][-1]["content"]) == {
        "question": QUESTION,
        "sources": [
            {
                "filename": Path(item["position"]["path"]).name,
                "position": item["position"],
                "code": item["fragment"],
            }
            for item in evidence
        ],
    }


@NEO4J_REQUIRED
def test_chat_citation_opens_persisted_catalog_neighbors(
    persisted_catalog_handoff: RelationshipHandoffResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAPH_RUN_DIR", str(FIXTURE_DIR))
    monkeypatch.setattr(main, "create_llm_provider", MockLlmProvider)
    symbols = {
        entity.name: entity
        for entity in persisted_catalog_handoff.all_entities.values()
        if isinstance(entity, SymbolObservationFact)
        and entity.source_span.path.endswith("/ProductResource.java")
        and entity.kind in {"class", "method"}
    }
    selected = symbols[".update()"]

    with TestClient(main.app) as client:
        chat = client.post(
            "/api/chat", json={"query": "How does ProductResource.update() work?", "step_id": STEP}
        )
        assert chat.status_code == 200
        events = [json.loads(line) for line in chat.text.splitlines()]
        (event,) = [event for event in events if event["type"] == "evidence"]
        (citation,) = [
            item
            for item in json.loads(event["text"])
            if item["position"]["path"] == selected.source_span.path
            and item["position"]["startLine"] == selected.source_span.start_line
        ]
        assert citation["position"]["stage"] == STEP
        summary = citation["symbol"]
        snapshot_id, observation_id = summary["snapshotId"], summary["observationId"]
        assert (snapshot_id, observation_id) == (selected.snapshot_id, selected.observation_id)
        response = client.get(
            f"/api/graph/snapshots/{snapshot_id}/observations/{observation_id}/neighbors"
        )

    assert response.status_code == 200
    body = response.json()
    assert body["symbol"]["snapshotId"] == selected.snapshot_id
    assert body["symbol"]["observationId"] == selected.observation_id
    assert body["symbol"]["name"] == selected.name
    assert body["symbol"]["kind"] == selected.kind
    rows = {row["symbol"]["observationId"]: row for row in body["neighbors"]}
    assert len(rows) == len(body["neighbors"])
    for name, kind, direction in (
        ("ProductResource", "DECLARES_MEMBER", "incoming"),
        (".sendMessageToKafka()", "CALLS", "outgoing"),
    ):
        expected = symbols[name]
        row = rows[expected.observation_id]
        assert row["symbol"]["snapshotId"] == expected.snapshot_id
        assert row["symbol"]["name"] == expected.name
        assert row["symbol"]["kind"] == expected.kind
        assert row["symbol"]["sourceStatus"] == "source_backed"
        assert (kind, direction) in {
            (edge["type"], edge["direction"]) for edge in row["relationships"]
        }


@NEO4J_REQUIRED
def test_chat_streams_commit_sha_mismatch_before_calling_model(
    persisted_catalog_handoff: RelationshipHandoffResult,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stale_dir = tmp_path / "stale-handoff"
    stale_dir.mkdir()
    shutil.copyfile(FIXTURE_DIR / "snapshot-identity.json", stale_dir / "snapshot-identity.json")
    rows = [
        json.loads(line)
        for line in (FIXTURE_DIR / "sources.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for row in rows:
        if row["repoId"] == REPOSITORY:
            row["commitSha"] = "0" * 40
    (stale_dir / "sources.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )

    monkeypatch.setenv("GRAPH_RUN_DIR", str(stale_dir))
    provider = MockLlmProvider()
    complete = AsyncMock(return_value="should not be called")
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"query": QUESTION, "step_id": STEP})

    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["type"] for event in events] == ["sources", "error"]
    assert events[-1]["code"] == "commit_sha_mismatch"
    complete.assert_not_awaited()


@NEO4J_REQUIRED
def test_catalog_handoff_persists_ownership_paths_and_supports_context_association(
    persisted_catalog_handoff: RelationshipHandoffResult,
) -> None:
    snapshot_id = persisted_catalog_handoff.snapshot_id
    ctx = load_snapshot_context(snapshot_id)

    assert ctx["snapshot"] is not None
    assert ctx["snapshot"]["analysis_id"] == snapshot_id
    assert ctx["snapshot"]["coverage_status"] == "partial"
    assert ctx["project"] is None
    assert "project" in ctx["snapshot"]["missing_context"]
    assert [stage["stage_id"] for stage in ctx["stages"]] == [STEP]
    assert len(ctx["components"]) == 1
    comp = ctx["components"][0]
    assert comp["component"]["repo_id"] == REPOSITORY
    assert comp["component_state"]["commit_sha"] == COMMIT_SHA
    assert comp["commit"]["commit_sha"] == COMMIT_SHA
    assert len(comp["files"]) == 10
    unextracted = [f["path"] for f in comp["files"] if f["extraction_status"] == "unextracted"]
    assert unextracted == [
        "Dockerfile",
        "src/main/resources/application.properties",
        "src/main/resources/import.sql",
    ]
    assert ctx["counts"]["scoped"] == persisted_catalog_handoff.entity_count
    assert ctx["counts"]["declared"] > 0
    assert ctx["counts"]["evidence_links"] > 0

    associated = associate_snapshot_context(
        snapshot_id,
        project_id="legacy-example-stages",
        project_name="IBM Application Modernization Example",
        handoff_dir=FIXTURE_DIR,
    )
    assert associated.project is not None
    assert associated.project.project_id == "legacy-example-stages"
    after_ctx = load_snapshot_context(snapshot_id)
    assert [stage["stage_key"] for stage in after_ctx["stages"]] == [
        f"legacy-example-stages:{STEP}"
    ]

    uri = os.environ["NEO4J_QUERY_TEST_URI"]
    with GraphDatabase.driver(uri, auth=("neo4j", "change-this")) as driver:
        routes, _, _ = driver.execute_query(
            "MATCH (:Project {project_id: 'legacy-example-stages'})-[:HAS_STAGE]->"
            "(st:Stage {stage_id: $step})-[:SELECTS_SNAPSHOT]->"
            "(s:Snapshot {snapshot_id: $snapshot_id})-[:HAS_COMPONENT]->"
            "(cs:ComponentState)-[:OF_COMPONENT]->(c:Component {repo_id: $repo_id}) "
            "MATCH (cs)-[:HAS_CODE_GRAPH]->(:CodeGraph)-[:HAS_FILE]->(f:File)"
            "-[:DECLARES]->(obs:SymbolObservation {kind: 'class'}) "
            "MATCH (ev:Evidence)-[:EVIDENCES]->(obs) "
            "WHERE obs.name IN ['ProductResource', 'CategoryResource'] "
            "RETURN st.stage_id AS stage, c.repo_id AS repo, f.path AS path, "
            "obs.name AS name, collect(DISTINCT ev.locator) AS locators ORDER BY name",
            step=STEP,
            snapshot_id=snapshot_id,
            repo_id=REPOSITORY,
            database_="neo4j",
        )
    assert [(r["stage"], r["repo"], r["name"]) for r in routes] == [
        (STEP, REPOSITORY, "CategoryResource"),
        (STEP, REPOSITORY, "ProductResource"),
    ]
    assert all(
        r["locators"]
        and all(loc.startswith(f"git:{REPOSITORY}@{COMMIT_SHA}:") for loc in r["locators"])
        for r in routes
    )

    restored = load_snapshot(snapshot_id)
    assert restored.all_entities == persisted_catalog_handoff.all_entities
    assert restored.all_relationships == persisted_catalog_handoff.all_relationships
