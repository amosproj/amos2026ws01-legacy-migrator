"""Check Catalog evidence from the recorded export and the persisted chat path."""

import json
import os
import shutil
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from typing import Never
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from neo4j import Driver
from neo4j.exceptions import Neo4jError

from app import main
from app.graph_fragments import (
    fragment_positions,
    load_catalog_symbols,
    resolve_question_fragments,
    resolve_symbol_fragments,
    select_question_symbols,
)
from app.llm import MockLlmProvider
from app.source_fragments import SourceFragmentError, resolve_fragment
from app.source_loader_adapter import LoaderFragmentFetcher
from app.symbol_query import load_symbol_records, query_component_symbols
from migration_assistant import api as migration_api
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.reference_source import load_config
from shared_contracts.records import SnapshotIdentity, SymbolObservationFact, SymbolQueryResult

FIXTURES = Path(__file__).parent / "fixtures"
HANDOFF_DIR = FIXTURES / "catalog-step-06-handoff"
REPOSITORY = "legacy-example-catalog-service"
COMMIT_SHA = "474422cf156eb9bcce4267578b089a15edcc3733"
STEP = "step-06"
ROUTE_LINES = {"CategoryResource": 17, "ProductResource": 28}
ROUTE_CLASS_ENDS = {"CategoryResource": 49, "ProductResource": 100}
ROUTE_QUESTION = "Where are the Product and Category endpoints implemented in the Catalog service?"


@pytest.fixture
def routes() -> SymbolQueryResult:
    records = load_symbol_records(FIXTURES / "catalog-service-step-06-entities.jsonl")
    return query_component_symbols(
        (
            record
            for record in records
            if record.payload.kind == "class" and record.payload.name in ROUTE_LINES
        ),
        STEP,
        REPOSITORY,
    )


@pytest.fixture
def fetcher() -> LoaderFragmentFetcher:
    return LoaderFragmentFetcher.from_export(FIXTURES / "catalog-service-step-06-sources.jsonl")


@pytest.mark.parametrize("step_id", [STEP, "step-05"])
def test_adapter_keeps_result_order_and_source_positions(
    routes: SymbolQueryResult, step_id: str
) -> None:
    result = routes.model_copy(update={"step_id": step_id})
    positions = fragment_positions(result)

    assert len(positions) == len(ROUTE_LINES)
    for symbol, position in zip(result.symbols, positions, strict=True):
        assert position.stage == step_id
        assert position.model_dump(exclude={"stage"}) == symbol.source_span.model_dump()


def test_adapter_preserves_optional_columns(routes: SymbolQueryResult) -> None:
    original = routes.symbols[0]
    span = original.source_span.model_copy(update={"start_column": 0, "end_column": 5})
    symbol = original.model_copy(update={"source_span": span})
    result = routes.model_copy(update={"symbols": [symbol], "total_symbols": 1})

    (position,) = fragment_positions(result)

    assert position.start_column == 0
    assert position.end_column == 5


def test_adapter_provides_positions_for_both_catalog_routes(
    routes: SymbolQueryResult, fetcher: LoaderFragmentFetcher
) -> None:
    fragments = [resolve_fragment(position, fetcher) for position in fragment_positions(routes)]

    assert {Path(fragment.position.path).stem for fragment in fragments} == ROUTE_LINES.keys()
    for symbol, fragment in zip(routes.symbols, fragments, strict=True):
        line = ROUTE_LINES[symbol.name]
        resource = symbol.name.removesuffix("Resource")
        assert fragment.fragment == f'@Path("/CustomerOrderServicesWeb/jaxrs/{resource}")'
        assert fragment.github_url == (
            f"https://github.com/legacy-modernization-example/{REPOSITORY}/blob/"
            f"{symbol.source_span.commit_sha}/{symbol.source_span.path}#L{line}-L{line}"
        )


def test_lookup_reports_stale_query_position(
    routes: SymbolQueryResult, fetcher: LoaderFragmentFetcher
) -> None:
    original = routes.symbols[0]
    stale_span = original.source_span.model_copy(update={"commit_sha": "0" * 40})
    stale_symbol = original.model_copy(update={"source_span": stale_span})
    stale_result = routes.model_copy(update={"symbols": [stale_symbol], "total_symbols": 1})
    (position,) = fragment_positions(stale_result)

    with pytest.raises(SourceFragmentError) as error:
        resolve_fragment(position, fetcher)

    assert error.value.code == "commit_sha_mismatch"


def test_adapter_accepts_empty_query_results() -> None:
    result = query_component_symbols([], STEP, REPOSITORY)

    assert fragment_positions(result) == []


@pytest.fixture(scope="module")
def handoff() -> RelationshipHandoffResult:
    return read_relationship_handoff(HANDOFF_DIR)


@pytest.fixture(scope="module")
def handoff_identity() -> SnapshotIdentity:
    return SnapshotIdentity.model_validate_json(
        (HANDOFF_DIR / "snapshot-identity.json").read_text(encoding="utf-8")
    )


@pytest.fixture(scope="module")
def handoff_fetcher() -> LoaderFragmentFetcher:
    return LoaderFragmentFetcher.from_export(HANDOFF_DIR / "sources.jsonl")


def test_load_catalog_symbols_reads_injected_snapshot(
    handoff: RelationshipHandoffResult,
    handoff_identity: SnapshotIdentity,
    handoff_fetcher: LoaderFragmentFetcher,
) -> None:
    result = load_catalog_symbols(
        STEP,
        handoff_identity,
        handoff_fetcher,
        load_entities=lambda snapshot_id: (
            handoff.all_entities.values()
            if snapshot_id == handoff_identity.snapshot_id
            else pytest.fail(snapshot_id)
        ),
    )

    assert result.step_id == STEP
    assert result.component == REPOSITORY
    assert result.total_symbols == len(result.symbols) > 0
    assert {symbol.name for symbol in result.symbols} >= ROUTE_LINES.keys()


def test_load_catalog_symbols_reports_lookup_errors(
    handoff: RelationshipHandoffResult,
    handoff_identity: SnapshotIdentity,
    handoff_fetcher: LoaderFragmentFetcher,
) -> None:
    def entities(_snapshot_id: str):
        return handoff.all_entities.values()

    with pytest.raises(SourceFragmentError) as missing_stage:
        load_catalog_symbols("step-05", handoff_identity, handoff_fetcher, load_entities=entities)
    assert missing_stage.value.code == "stage_not_loaded"

    stale_member = handoff_identity.source_members[0].model_copy(update={"commit_sha": "0" * 40})
    stale_identity = handoff_identity.model_copy(update={"source_members": [stale_member]})
    with pytest.raises(SourceFragmentError) as mismatch:
        load_catalog_symbols(STEP, stale_identity, handoff_fetcher, load_entities=entities)
    assert mismatch.value.code == "commit_sha_mismatch"

    def raise_neo4j(_snapshot_id: str) -> Never:
        raise Neo4jError("connection failed")

    with pytest.raises(SourceFragmentError) as neo4j_err:
        load_catalog_symbols(STEP, handoff_identity, handoff_fetcher, load_entities=raise_neo4j)
    assert neo4j_err.value.code == "graph_lookup_failed"

    with pytest.raises(SourceFragmentError) as empty_err:
        load_catalog_symbols(STEP, handoff_identity, handoff_fetcher, load_entities=lambda _: ())
    assert empty_err.value.code == "catalog_not_loaded"


def test_select_question_symbols_matches_routes_and_named_symbols(
    handoff: RelationshipHandoffResult,
    handoff_identity: SnapshotIdentity,
    handoff_fetcher: LoaderFragmentFetcher,
) -> None:
    catalog = load_catalog_symbols(
        STEP,
        handoff_identity,
        handoff_fetcher,
        load_entities=lambda _: handoff.all_entities.values(),
    )

    route_hits = select_question_symbols(ROUTE_QUESTION, catalog)
    assert {symbol.name for symbol in route_hits.symbols} == ROUTE_LINES.keys()
    assert route_hits.total_symbols == 2

    method_hits = select_question_symbols("How does setCategories work?", catalog)
    assert {symbol.name for symbol in method_hits.symbols} == {".setCategories()"}
    assert method_hits.total_symbols == 1

    with pytest.raises(SourceFragmentError) as no_hits:
        select_question_symbols("Where is the Checkout endpoint in Catalog?", catalog)
    assert no_hits.value.code == "no_source_hits"


def test_resolve_question_fragments_returns_pinned_catalog_routes(
    handoff: RelationshipHandoffResult,
    handoff_identity: SnapshotIdentity,
    handoff_fetcher: LoaderFragmentFetcher,
) -> None:
    def entities(_snapshot_id: str):
        return handoff.all_entities.values()

    fragments = resolve_question_fragments(
        ROUTE_QUESTION,
        STEP,
        handoff_identity,
        handoff_fetcher,
        load_entities=entities,
    )
    direct = resolve_symbol_fragments(
        select_question_symbols(
            ROUTE_QUESTION,
            load_catalog_symbols(STEP, handoff_identity, handoff_fetcher, load_entities=entities),
        ),
        handoff_fetcher,
    )

    assert fragments == direct
    assert {Path(fragment.position.path).stem for fragment in fragments} == ROUTE_LINES.keys()
    for fragment in fragments:
        name = Path(fragment.position.path).stem
        resource = name.removesuffix("Resource")
        assert fragment.position.start_line == ROUTE_LINES[name]
        assert fragment.position.end_line == ROUTE_CLASS_ENDS[name]
        assert (
            fragment.fragment.splitlines()[0]
            == f'@Path("/CustomerOrderServicesWeb/jaxrs/{resource}")'
        )
        assert fragment.github_url == (
            f"https://github.com/legacy-modernization-example/{REPOSITORY}/blob/"
            f"{COMMIT_SHA}/{fragment.position.path}"
            f"#L{ROUTE_LINES[name]}-L{ROUTE_CLASS_ENDS[name]}"
        )


def test_chat_streams_catalog_routes_and_errors_without_neo4j(
    handoff: RelationshipHandoffResult, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAPH_RUN_DIR", str(HANDOFF_DIR))

    def load_snapshot(snapshot_id: str, *, driver: Driver) -> RelationshipHandoffResult:
        assert snapshot_id == handoff.snapshot_id
        return handoff

    monkeypatch.setattr(migration_api, "load_snapshot", load_snapshot)
    provider = MockLlmProvider()
    complete = AsyncMock(
        return_value="The Catalog route declarations are in both resource classes."
    )
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"query": ROUTE_QUESTION, "step_id": STEP})
        ignored_conversation = client.post(
            "/api/chat", json={"query": ROUTE_QUESTION, "conversation_id": "step-05"}
        )
        missing_stage = client.post(
            "/api/chat", json={"query": ROUTE_QUESTION, "step_id": "step-05"}
        )
        no_hits = client.post(
            "/api/chat",
            json={"query": "Where is the Checkout endpoint in Catalog?", "step_id": STEP},
        )

    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["type"] for event in events] == ["sources", "evidence", "content"]
    evidence = json.loads(events[1]["text"])
    assert len(evidence) == 2
    expected_symbols = {
        entity.name: entity
        for entity in handoff.all_entities.values()
        if isinstance(entity, SymbolObservationFact)
        and entity.kind == "class"
        and entity.name in ROUTE_LINES
    }
    assert {Path(item["position"]["path"]).stem for item in evidence} == expected_symbols.keys()
    for item in evidence:
        name = Path(item["position"]["path"]).stem
        line = ROUTE_LINES[name]
        end = ROUTE_CLASS_ENDS[name]
        assert item["position"]["stage"] == STEP
        assert item["position"]["startLine"] == line
        assert item["position"]["endLine"] == end
        assert item["githubUrl"].endswith(
            f"/{COMMIT_SHA}/{item['position']['path']}#L{line}-L{end}"
        )
        assert item["fragment"].splitlines()[0] == (
            f'@Path("/CustomerOrderServicesWeb/jaxrs/{name.removesuffix("Resource")}")'
        )
    model_call = complete.await_args
    assert model_call is not None
    assert json.loads(model_call.args[0][-1]["content"]) == {
        "question": ROUTE_QUESTION,
        "sources": [
            {
                "filename": Path(item["position"]["path"]).name,
                "position": item["position"],
                "code": item["fragment"],
            }
            for item in evidence
        ],
    }

    conv_events = [json.loads(line) for line in ignored_conversation.text.splitlines()]
    assert [event["type"] for event in conv_events] == ["sources", "evidence", "content"]

    for failure, code in ((missing_stage, "stage_not_loaded"), (no_hits, "no_source_hits")):
        err_events = [json.loads(line) for line in failure.text.splitlines()]
        assert [event["type"] for event in err_events] == ["sources", "error"]
        assert err_events[-1]["code"] == code

    stale_run = tmp_path / "stale-run"
    stale_run.mkdir()
    shutil.copyfile(HANDOFF_DIR / "snapshot-identity.json", stale_run / "snapshot-identity.json")
    rows = [json.loads(line) for line in (HANDOFF_DIR / "sources.jsonl").read_text().splitlines()]
    for row in rows:
        if row["repoId"] == REPOSITORY:
            row["commitSha"] = "0" * 40
    (stale_run / "sources.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    monkeypatch.setenv("GRAPH_RUN_DIR", str(stale_run))
    with TestClient(main.app) as client:
        stale = client.post("/api/chat", json={"query": ROUTE_QUESTION, "step_id": STEP})
    stale_events = [json.loads(line) for line in stale.text.splitlines()]
    assert [event["type"] for event in stale_events] == ["sources", "error"]
    assert stale_events[-1]["code"] == "commit_sha_mismatch"

    for item in evidence:
        expected = expected_symbols[Path(item["position"]["path"]).stem]
        span = expected.source_span.model_dump(by_alias=True, exclude_none=True)
        assert item["position"] == {**span, "stage": STEP}
        assert "symbol" in item
        summary = item["symbol"]
        assert summary["snapshotId"] == expected.snapshot_id
        assert summary["observationId"] == expected.observation_id
        assert summary["name"] == expected.name
        assert summary["kind"] == expected.kind
        assert summary["sourceStatus"] == "source_backed"
        if "repoId" in summary:
            assert summary["repoId"] == expected.repo_id
        if "sourceSpan" in summary:
            assert summary["sourceSpan"] == span
        if "githubUrl" in summary:
            assert summary["githubUrl"] == item["githubUrl"]
        assert "neighbors" not in item
        assert "neighbors" not in summary


def test_chat_keeps_both_observations_with_the_same_source_span(
    handoff: RelationshipHandoffResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = next(
        entity
        for entity in handoff.all_entities.values()
        if isinstance(entity, SymbolObservationFact) and entity.name == ".update()"
    )
    second = original.model_copy(
        update={
            "record_id": "a" * 64,
            "observation_id": "b" * 64,
            "qualified_name": f"{original.qualified_name}::overload",
        }
    )
    observations = (original, second)
    snapshot = replace(
        handoff,
        all_entities={entity.record_id: entity for entity in observations},
        entity_count=len(observations),
        all_relationships={},
        relationship_count=0,
    )
    monkeypatch.setenv("GRAPH_RUN_DIR", str(HANDOFF_DIR))
    monkeypatch.setattr(migration_api, "load_snapshot", lambda _, **kwargs: snapshot)
    provider = MockLlmProvider()
    complete = AsyncMock(return_value="Both observations share this source.")
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)

    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat", json={"query": "How does update work?", "step_id": STEP}
        )

    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    (event,) = [event for event in events if event["type"] == "evidence"]
    evidence = json.loads(event["text"])
    assert len(evidence) == len(observations)
    assert evidence[0]["position"] == evidence[1]["position"]
    assert evidence[0]["githubUrl"] == evidence[1]["githubUrl"]
    assert evidence[0]["fragment"] == evidence[1]["fragment"]
    assert all("symbol" in item for item in evidence)
    assert {
        (item["symbol"]["snapshotId"], item["symbol"]["observationId"]) for item in evidence
    } == {(entity.snapshot_id, entity.observation_id) for entity in observations}
    llm_input = complete.await_args
    assert llm_input is not None
    assert len(json.loads(llm_input.args[0][-1]["content"])["sources"]) == 1


@pytest.mark.skipif(
    not (os.environ.get("NEO4J_QUERY_TEST_URI") and os.environ.get("REFERENCE_SOURCE")),
    reason="set NEO4J_QUERY_TEST_URI and REFERENCE_SOURCE for the persisted chat example",
)
def test_chat_uses_the_persisted_catalog_fragments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEO4J_URI", os.environ["NEO4J_QUERY_TEST_URI"])
    config = load_config(
        Path(__file__).parents[1] / "code-ingestion-pipeline/config/reference-source.yaml"
    ).model_copy(
        update={
            "source": str(Path(os.environ["REFERENCE_SOURCE"]).expanduser().resolve()),
            "workspace": tmp_path / "checkout",
            "stage": STEP,
            "components": [],
        }
    )
    run: Path = (
        import_module("migration_assistant.api")
        .ingest_step(config, tmp_path / "runs")
        .run_directory
    )
    monkeypatch.setenv("GRAPH_RUN_DIR", str(run))
    provider = MockLlmProvider()
    complete = AsyncMock(
        return_value="The Catalog route declarations are in both resource classes."
    )
    monkeypatch.setattr(provider, "complete", complete)
    monkeypatch.setattr(main, "create_llm_provider", lambda: provider)
    question = "Where are the Product and Category endpoints implemented in the Catalog service?"
    data = {"query": question, "step_id": STEP}

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json=data)
        missing_stage = client.post("/api/chat", json={**data, "step_id": "step-05"})
        no_hits = client.post(
            "/api/chat", json={**data, "query": "Where is the Checkout endpoint in Catalog?"}
        )
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["type"] for event in events] == ["sources", "evidence", "content"]
    evidence = json.loads(events[1]["text"])
    assert len(evidence) == 2
    for item in evidence:
        name = Path(item["position"]["path"]).stem
        line = ROUTE_LINES[name]
        end = ROUTE_CLASS_ENDS[name]
        assert item["position"]["startLine"] == line
        assert item["position"]["endLine"] == end
        assert item["githubUrl"].endswith(f"/{name}.java#L{line}-L{end}")
        route = name.removesuffix("Resource")
        lines = item["fragment"].splitlines()
        assert len(lines) == end - line + 1
        assert lines[0] == f'@Path("/CustomerOrderServicesWeb/jaxrs/{route}")'
        assert lines[-1] == "}"
    model_call = complete.await_args
    assert model_call is not None
    assert json.loads(model_call.args[0][-1]["content"]) == {
        "question": question,
        "sources": [
            {
                "filename": Path(item["position"]["path"]).name,
                "position": item["position"],
                "code": item["fragment"],
            }
            for item in evidence
        ],
    }
    for failure, code in ((missing_stage, "stage_not_loaded"), (no_hits, "no_source_hits")):
        events = [json.loads(line) for line in failure.text.splitlines()]
        assert [event["type"] for event in events] == ["sources", "error"]
        assert events[-1]["code"] == code

    stale_run = tmp_path / "stale-run"
    stale_run.mkdir()
    shutil.copyfile(run / "snapshot-identity.json", stale_run / "snapshot-identity.json")
    rows = [json.loads(line) for line in (run / "sources.jsonl").read_text().splitlines()]
    for row in rows:
        if row["repoId"] == REPOSITORY:
            row["commitSha"] = "0" * 40
    (stale_run / "sources.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    monkeypatch.setenv("GRAPH_RUN_DIR", str(stale_run))
    with TestClient(main.app) as client:
        stale = client.post("/api/chat", json=data)
    events = [json.loads(line) for line in stale.text.splitlines()]
    assert [event["type"] for event in events] == ["sources", "error"]
    assert events[-1]["code"] == "commit_sha_mismatch"
    complete.assert_awaited_once()
