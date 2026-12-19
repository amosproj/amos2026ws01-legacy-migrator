"""Pytest coverage for the query API request/response contract (tickets #24/#25)."""

import json
import shutil
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from neo4j import Driver
from neo4j.exceptions import ServiceUnavailable

from app.llm import LlmError
from app.main import app
from app.query_service import LlmQueryService
from app.source_fragments import SourceFragment
from app.symbol_query import SnapshotEntity
from migration_assistant import api as migration_api
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    SCHEMA_VERSION,
    ExternalSymbolObservationFact,
    RelationshipFact,
    SnapshotIdentity,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.snapshot_identity import compute_snapshot_identity

CATALOG_RUN = Path(__file__).parent / "fixtures/catalog-step-06-handoff"


@pytest.fixture(autouse=True)
def _mock_llm_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """No provider configured: the API must run on the mock LLM provider."""
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_NAME", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GRAPH_RUN_DIR", raising=False)


def _parse_events(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_health_returns_ok_with_model() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "sunsettracker-backend"
    assert isinstance(body["version"], str)
    assert body["model"] == "mock"


def test_chat_streams_sources_then_content() -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"query": "How far along is the migration?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = _parse_events(response)
    assert events[0]["type"] == "sources"
    assert json.loads(events[0]["text"]) == ["llm:mock"]
    content = "".join(e["text"] for e in events if e["type"] == "content")
    assert "Mock LLM reply" in content


def test_chat_streams_thinking_events_from_provider() -> None:
    """Reasoning deltas from the provider surface as thinking events."""

    class ThinkingMockProvider:
        name = "thinking-mock"

        async def complete(self, messages):
            return "done"

        async def stream_reply(self, messages):
            yield ("thinking", "reasoning step")
            yield ("content", "Answer")
            yield ("content", " text")

        async def aclose(self) -> None:
            pass

    original_state = dict(app.state._state)
    try:
        with TestClient(app) as client:
            app.state.query_service = LlmQueryService(ThinkingMockProvider())
            response = client.post("/api/chat", json={"query": "q"})
    finally:
        app.state._state.clear()
        app.state._state.update(original_state)

    events = _parse_events(response)
    kinds = [e["type"] for e in events]
    assert kinds == ["sources", "thinking", "content", "content"]
    assert events[1] == {"type": "thinking", "text": "reasoning step"}
    content = "".join(e["text"] for e in events if e["type"] == "content")
    assert content == "Answer text"


def test_chat_passes_query_to_query_service() -> None:
    calls: list[str] = []

    class RecordingQueryService:
        def sources(self) -> list[str]:
            return ["test:source"]

        def stream_answer(self, query: str, *, evidence: Sequence[SourceFragment] = ()):
            assert not evidence
            calls.append(query)

            async def stream():
                yield ("content", "recorded")

            return stream()

    with TestClient(app) as client:
        app.state.query_service = RecordingQueryService()
        response = client.post("/api/chat", json={"query": "test", "conversation_id": "step-06"})

    assert response.status_code == 200
    assert calls == ["test"]
    assert "recorded" in response.text


def test_chat_rejects_empty_query() -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"query": ""})

    assert response.status_code == 422


def test_chat_rejects_missing_query() -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={})

    assert response.status_code == 422


def test_chat_rejects_oversized_query() -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"query": "x" * 32_001})

    assert response.status_code == 422


def test_chat_rejects_wrong_type() -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"query": ["not", "a", "string"]})

    assert response.status_code == 422


def test_chat_maps_llm_abort_error_to_actionable_gateway_error() -> None:
    class FailingQueryService:
        def sources(self) -> list[str]:
            return []

        def stream_answer(
            self, query: str, *, evidence: Sequence[SourceFragment] = ()
        ) -> AsyncIterator[str]:
            async def stream() -> AsyncIterator[str]:
                raise LlmError("signal is aborted without reason")
                yield ""

            return stream()

    with TestClient(app) as client:
        app.state.query_service = FailingQueryService()
        response = client.post("/api/chat", json={"query": "test"})

    assert response.status_code == 200
    events = _parse_events(response)
    assert events[-1] == {"type": "error", "text": "signal is aborted without reason"}


def test_repositories_returns_camel_case_list() -> None:
    with TestClient(app) as client:
        response = client.get("/api/repositories")

    assert response.status_code == 200
    repositories = response.json()
    assert isinstance(repositories, list) and repositories
    first = repositories[0]
    # The frontend Repository type expects camelCase field names.
    for key in ("id", "provider", "providerLabel", "fullName", "defaultBranch", "isPrivate"):
        assert key in first
    assert first["branches"]


def test_diff_explain_returns_structured_comparison() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/diff/explain",
            json={
                "repository": "amosproj/example",
                "provider": "github",
                "base": "main",
                "head": "feature/account-api",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["risk"] == "medium"
    assert body["files"][0]["path"] == "src/account/account-service.ts"
    assert body["warnings"]


def test_diff_explain_rejects_invalid_provider() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/diff/explain",
            json={
                "repository": "amosproj/example",
                "provider": "unknown",
                "base": "main",
                "head": "feature",
            },
        )

    assert response.status_code == 422


@pytest.fixture(scope="module")
def catalog_observation() -> SymbolObservationFact:
    handoff = read_relationship_handoff(CATALOG_RUN)
    return next(
        entity
        for entity in handoff.all_entities.values()
        if isinstance(entity, SymbolObservationFact) and entity.name == ".update()"
    )


def _neighborhood(
    snapshot_id: str,
    entities: Sequence[SnapshotEntity] = (),
    relationships: Sequence[RelationshipFact] = (),
) -> RelationshipHandoffResult:
    return RelationshipHandoffResult(
        snapshot_id=snapshot_id,
        entity_count=len(entities),
        relationship_count=len(relationships),
        all_entities={entity.record_id: entity for entity in entities},
        all_relationships={relationship.record_id: relationship for relationship in relationships},
    )


def _stub_neighbor_read(
    monkeypatch: pytest.MonkeyPatch,
    results: dict[tuple[str, str], RelationshipHandoffResult],
) -> None:
    def load_observation_neighbors(
        snapshot_id: str, observation_id: str, *, driver: Driver
    ) -> RelationshipHandoffResult:
        return results.get((snapshot_id, observation_id), _neighborhood(snapshot_id))

    # The one-hop pipeline read returns the selected observation and its adjacent facts.
    monkeypatch.setattr(
        migration_api, "load_observation_neighbors", load_observation_neighbors, raising=False
    )


def _neighbors_url(snapshot_id: str, observation_id: str) -> str:
    return f"/api/graph/snapshots/{snapshot_id}/observations/{observation_id}/neighbors"


def test_graph_neighbors_group_distinct_types_and_directions(
    catalog_observation: SymbolObservationFact, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = catalog_observation
    external = ExternalSymbolObservationFact(
        schema_version=SCHEMA_VERSION,
        record_type="ExternalSymbolObservation",
        record_id="1" * 64,
        snapshot_id=selected.snapshot_id,
        observation_id="2" * 64,
        name="KafkaProducer",
        qualified_name="kafka.KafkaProducer",
    )
    unresolved = UnresolvedSymbolObservationFact(
        schema_version=SCHEMA_VERSION,
        record_type="UnresolvedSymbolObservation",
        record_id="3" * 64,
        snapshot_id=selected.snapshot_id,
        observation_id="4" * 64,
        name=".publish()",
        qualified_name="Publisher.publish",
        kind="method",
        repo_id=selected.repo_id,
    )
    relationships = [
        RelationshipFact(
            schema_version=SCHEMA_VERSION,
            record_type="Relationship",
            record_id=f"{index:064x}",
            snapshot_id=selected.snapshot_id,
            relationship_type=kind,
            source_observation_id=source.observation_id,
            target_observation_id=target.observation_id,
        )
        for index, (kind, source, target) in enumerate(
            [
                ("CALLS", selected, external),
                ("CALLS", external, selected),
                ("REFERENCES", selected, external),
                ("CALLS", selected, external),
                ("CALLS", selected, unresolved),
                ("contains", unresolved, selected),
                ("CALLS", selected, selected),
            ]
        )
    ]
    _stub_neighbor_read(
        monkeypatch,
        {
            (selected.snapshot_id, selected.observation_id): _neighborhood(
                selected.snapshot_id, [selected, external, unresolved], relationships
            )
        },
    )

    with TestClient(app) as client:
        response = client.get(_neighbors_url(selected.snapshot_id, selected.observation_id))

    assert response.status_code == 200
    body = response.json()
    symbol = body["symbol"]
    assert (symbol["snapshotId"], symbol["observationId"]) == (
        selected.snapshot_id,
        selected.observation_id,
    )
    assert (symbol["name"], symbol["kind"], symbol["sourceStatus"]) == (
        selected.name,
        selected.kind,
        "source_backed",
    )
    assert len(body["neighbors"]) == 2
    assert [row["symbol"]["name"] for row in body["neighbors"]] == [unresolved.name, external.name]
    rows = {row["symbol"]["observationId"]: row for row in body["neighbors"]}
    assert rows.keys() == {external.observation_id, unresolved.observation_id}
    for entity, kind, status in (
        (external, "external", "external"),
        (unresolved, unresolved.kind, "unresolved"),
    ):
        summary = rows[entity.observation_id]["symbol"]
        assert summary["snapshotId"] == selected.snapshot_id
        assert summary["name"] == entity.name
        assert summary["kind"] == kind
        assert summary["sourceStatus"] == status
        assert summary.get("sourceSpan") is None
        assert summary.get("githubUrl") is None

    assert [
        (edge["type"], edge["direction"], edge["label"])
        for edge in rows[unresolved.observation_id]["relationships"]
    ] == [("CALLS", "outgoing", "Calls"), ("contains", "incoming", "Contained in")]
    external_edges = rows[external.observation_id]["relationships"]
    assert len(external_edges) == 3
    assert {(edge["type"], edge["direction"], edge["label"]) for edge in external_edges} == {
        ("CALLS", "outgoing", "Calls"),
        ("CALLS", "incoming", "Called by"),
        ("REFERENCES", "outgoing", "References"),
    }


def test_graph_neighbors_link_to_the_neo4j_browser_only_when_configured(
    catalog_observation: SymbolObservationFact, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = catalog_observation
    _stub_neighbor_read(
        monkeypatch,
        {
            (selected.snapshot_id, selected.observation_id): _neighborhood(
                selected.snapshot_id, [selected]
            )
        },
    )
    url = _neighbors_url(selected.snapshot_id, selected.observation_id)

    monkeypatch.delenv("NEO4J_BROWSER_URL", raising=False)
    with TestClient(app) as client:
        unconfigured = client.get(url).json()
    monkeypatch.setenv(
        "NEO4J_BROWSER_URL", "http://localhost:7474/browser/?dbms=neo4j://neo4j@localhost:7687"
    )
    with TestClient(app) as client:
        configured = client.get(url).json()

    assert "graphBrowserUrl" not in unconfigured
    link = configured["graphBrowserUrl"]
    assert link.startswith("http://localhost:7474/browser/?dbms=neo4j%3A%2F%2Fneo4j%40localhost")
    assert "cmd=edit" in link
    assert selected.observation_id in link


def test_graph_neighbors_follow_an_earlier_citation_with_a_different_chat_snapshot(
    catalog_observation: SymbolObservationFact, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    earlier = catalog_observation
    identity = SnapshotIdentity.model_validate_json(
        (CATALOG_RUN / "snapshot-identity.json").read_text()
    )
    later_identity = compute_snapshot_identity(
        {member.repo_id: member.commit_sha for member in identity.source_members},
        [extractor.model_dump() for extractor in identity.extractors],
        {**identity.extraction_config, "testRun": "later"},
    )
    later = earlier.model_copy(update={"snapshot_id": later_identity.snapshot_id})
    snapshots = {
        symbol.snapshot_id: _neighborhood(symbol.snapshot_id, [symbol])
        for symbol in (earlier, later)
    }
    monkeypatch.setattr(
        migration_api, "load_snapshot", lambda snapshot_id, **kwargs: snapshots[snapshot_id]
    )
    results = {}
    expected_neighbor_ids = {}
    for symbol, neighbor_id in ((earlier, "5" * 64), (later, "6" * 64)):
        neighbor = ExternalSymbolObservationFact(
            schema_version=SCHEMA_VERSION,
            record_type="ExternalSymbolObservation",
            record_id=neighbor_id,
            snapshot_id=symbol.snapshot_id,
            observation_id=neighbor_id,
            name=f"Dependency{neighbor_id[0]}",
            qualified_name=f"catalog.Dependency{neighbor_id[0]}",
        )
        edge = RelationshipFact(
            schema_version=SCHEMA_VERSION,
            record_type="Relationship",
            record_id="7" * 64,
            snapshot_id=symbol.snapshot_id,
            relationship_type="CALLS",
            source_observation_id=symbol.observation_id,
            target_observation_id=neighbor.observation_id,
        )
        results[symbol.snapshot_id, symbol.observation_id] = _neighborhood(
            symbol.snapshot_id, [symbol, neighbor], [edge]
        )
        expected_neighbor_ids[symbol.snapshot_id] = neighbor.observation_id
    _stub_neighbor_read(monkeypatch, results)

    (tmp_path / "snapshot-identity.json").write_text(later_identity.model_dump_json(by_alias=True))
    shutil.copyfile(CATALOG_RUN / "sources.jsonl", tmp_path / "sources.jsonl")
    request = {"query": "How does update work?", "step_id": "step-06"}
    citations = []
    for run in (CATALOG_RUN, tmp_path):
        monkeypatch.setenv("GRAPH_RUN_DIR", str(run))
        with TestClient(app) as client:
            response = client.post("/api/chat", json=request)
        assert response.status_code == 200
        (event,) = [event for event in _parse_events(response) if event["type"] == "evidence"]
        (item,) = json.loads(event["text"])
        assert item["position"]["stage"] == request["step_id"]
        assert "symbol" in item
        citations.append(item["symbol"])

    with TestClient(app) as client:
        for citation, observation in zip(citations, (earlier, later), strict=True):
            snapshot_id, observation_id = citation["snapshotId"], citation["observationId"]
            assert (snapshot_id, observation_id) == (
                observation.snapshot_id,
                observation.observation_id,
            )
            response = client.get(_neighbors_url(snapshot_id, observation_id))
            assert response.status_code == 200
            body = response.json()
            assert body["symbol"]["snapshotId"] == snapshot_id
            assert body["symbol"]["observationId"] == observation_id
            (neighbor,) = body["neighbors"]
            assert neighbor["symbol"]["snapshotId"] == snapshot_id
            assert neighbor["symbol"]["observationId"] == expected_neighbor_ids[snapshot_id]


@pytest.mark.parametrize("lookup", ["isolated", "unknown_snapshot", "unknown_observation"])
def test_graph_neighbors_distinguish_isolation_from_missing_symbols(
    lookup: str, catalog_observation: SymbolObservationFact, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id, observation_id = (
        catalog_observation.snapshot_id,
        catalog_observation.observation_id,
    )
    _stub_neighbor_read(
        monkeypatch,
        {(snapshot_id, observation_id): _neighborhood(snapshot_id, [catalog_observation])},
    )
    requested_snapshot = "8" * 64 if lookup == "unknown_snapshot" else snapshot_id
    requested_observation = "9" * 64 if lookup == "unknown_observation" else observation_id
    with TestClient(app) as client:
        response = client.get(_neighbors_url(requested_snapshot, requested_observation))

    if lookup == "isolated":
        assert response.status_code == 200
        body = response.json()
        assert body["symbol"]["snapshotId"] == snapshot_id
        assert body["symbol"]["observationId"] == observation_id
        assert body["neighbors"] == []
    else:
        assert response.status_code == 404
        detail = response.json()["detail"]
        assert isinstance(detail, dict)
        assert detail["code"] == "symbol_not_found"
        assert detail["message"].strip()


def test_graph_neighbors_sanitize_graph_read_failure(
    catalog_observation: SymbolObservationFact, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver_detail = "Unable to connect to Bolt at db.internal.example:7687"

    drivers = []

    def fail_connectivity(driver, *args, **kwargs):
        drivers.append(driver)
        raise ServiceUnavailable(driver_detail)

    monkeypatch.setattr(Driver, "execute_query", fail_connectivity)
    with TestClient(app) as client:
        url = _neighbors_url(catalog_observation.snapshot_id, catalog_observation.observation_id)
        response = client.get(url)
        assert client.get(url).status_code == 503

    assert len(drivers) == 2
    assert drivers[0] is drivers[1]

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "graph_lookup_failed"
    assert detail["message"].strip()
    assert driver_detail not in response.text
    assert "db.internal.example" not in response.text


def test_graph_neighbors_sanitizes_a_missing_endpoint(
    catalog_observation: SymbolObservationFact, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = catalog_observation
    edge = RelationshipFact(
        schema_version=SCHEMA_VERSION,
        record_type="Relationship",
        record_id="f" * 64,
        snapshot_id=selected.snapshot_id,
        relationship_type="CALLS",
        source_observation_id=selected.observation_id,
        target_observation_id="missing",
    )
    _stub_neighbor_read(
        monkeypatch,
        {
            (selected.snapshot_id, selected.observation_id): _neighborhood(
                selected.snapshot_id, [selected], [edge]
            )
        },
    )
    with TestClient(app) as client:
        response = client.get(_neighbors_url(selected.snapshot_id, selected.observation_id))

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "graph_lookup_failed"
