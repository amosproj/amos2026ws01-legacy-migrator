"""Neo4j-backed Catalog handoff and chat integration tests."""

import json
import os
import shutil
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from neo4j import GraphDatabase

from app import main
from app.llm import MockLlmProvider
from app.source_loader_adapter import LoaderFragmentFetcher
from migration_assistant.adapters.outbound.database_access import extract_database_access
from migration_assistant.adapters.outbound.neo4j import Neo4jPersistenceWriter
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from migration_assistant.api import (
    associate_snapshot_context,
    load_database_access,
    load_snapshot,
    load_snapshot_context,
    persist_handoff,
)
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from shared_contracts.records import (
    SnapshotIdentity,
    SourceSpan,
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
            driver.execute_query(
                "MATCH (n) WHERE (n:Table OR n:Datastore) AND n.snapshot_id = $snapshot_id "
                "DETACH DELETE n",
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


@NEO4J_REQUIRED
def test_verifies_monolith_db2_product_access_and_catalog_postgresql_updates_in_neo4j(
    persisted_catalog_handoff: RelationshipHandoffResult,
) -> None:
    """Verify Research 3c Catalog PostgreSQL updates and Monolith Db2 Product reads via Neo4j."""
    catalog_snapshot = persisted_catalog_handoff.snapshot_id
    uri = os.environ["NEO4J_QUERY_TEST_URI"]

    # 1. Verify committed Catalog step-06 fixture database access persisted via `persist_handoff`.
    restored_catalog_db = load_database_access(catalog_snapshot)
    assert [d.datastore_key for d in restored_catalog_db.datastores] == [
        "postgresql:postgres:postgres"
    ]
    assert {t.canonical_name for t in restored_catalog_db.tables} == {
        "category",
        "product",
        "productcategory",
    }

    with GraphDatabase.driver(uri, auth=("neo4j", "change-this")) as driver:
        pg_updates, _, _ = driver.execute_query(
            "MATCH (:Snapshot {snapshot_id: $snapshot_id})-[:HAS_COMPONENT]->"
            "(cs:ComponentState)-[:OF_COMPONENT]->(c:Component {repo_id: $repo_id}) "
            "MATCH (cs)-[:HAS_CODE_GRAPH]->(:CodeGraph)-[:HAS_MEMBER]->"
            "(sym:SymbolObservation)-[r:WRITES_TABLE {resolution_status: 'resolved'}]->"
            "(t:Table {canonical_name: 'product'})<-[:STORES]-"
            "(ds:Datastore {kind: 'postgresql', resolution_status: 'resolved'}) "
            "MATCH (ev:Evidence)-[:EVIDENCES]->(t) "
            "RETURN c.repo_id AS repo, sym.name AS symbol, r.access_kind AS access_kind, "
            "r.operations AS operations, r.evidence_locators AS locators, "
            "ds.host AS host, ds.port AS port, ds.database_name AS db_name, "
            "count(DISTINCT ev) AS table_ev_count",
            snapshot_id=catalog_snapshot,
            repo_id=REPOSITORY,
            database_="neo4j",
        )
        assert len(pg_updates) == 1
        upd = pg_updates[0]
        assert (upd["repo"], upd["symbol"], upd["access_kind"], upd["operations"]) == (
            REPOSITORY,
            ".update()",
            "write",
            ["jpa_persist"],
        )
        assert (upd["host"], upd["port"], upd["db_name"]) == ("postgres", 5432, "postgres")
        assert upd["table_ev_count"] >= 1
        assert any("ProductResource.java#L65-L65" in loc for loc in upd["locators"])
        assert any("application.properties#L6-L6" in loc for loc in upd["locators"])

        # Mapping-only and initialization edges must never appear as WRITES_TABLE.
        pc_writes, _, _ = driver.execute_query(
            "MATCH (:Table {snapshot_id: $snapshot_id, canonical_name: 'productcategory'})"
            "<-[r:WRITES_TABLE]-() RETURN count(r) AS cnt",
            snapshot_id=catalog_snapshot,
            database_="neo4j",
        )
        assert pc_writes[0]["cnt"] == 0

        # 2. Persist a combined multi-component step-06 snapshot (Monolith + Catalog + Db2 + Dojo)
        #    and verify monolith Product read on Db2 alongside Catalog Product update on PostgreSQL.
        combined_snapshot = f"step06-db-verify-{uuid4().hex}"
        sha_mono = "73ab85c" + "0" * 33
        sha_db2 = "129ed26" + "0" * 33
        sha_dojo = "3b8b20d" + "0" * 33
        catalog_sources = [
            json.loads(line)
            for line in (FIXTURE_DIR / "sources.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        mono_sources = [
            {
                "repoId": "legacy-example-monolith",
                "commitSha": sha_mono,
                "path": "src/main/resources/META-INF/persistence.xml",
                "language": "xml",
                "content": (
                    '<persistence><persistence-unit name="jpa-unit">'
                    "<jta-data-source>jdbc/orderds</jta-data-source>"
                    "</persistence-unit></persistence>"
                ),
            },
            {
                "repoId": "legacy-example-monolith",
                "commitSha": sha_mono,
                "path": "src/main/liberty/config/server.xml",
                "language": "xml",
                "content": (
                    "<server>"
                    '<!-- <dataSource jndiName="jdbc/orderds"><properties.db2.jcc '
                    'serverName="inactive" databaseName="OLD"/></dataSource> -->'
                    '<dataSource jndiName="jdbc/orderds"><properties.db2.jcc '
                    'serverName="storefront-db2" portNumber="50000" databaseName="ORDERDB"/>'
                    "</dataSource></server>"
                ),
            },
            {
                "repoId": "legacy-example-monolith",
                "commitSha": sha_mono,
                "path": "src/main/java/org/pwte/example/domain/Product.java",
                "language": "java",
                "content": (
                    "package org.pwte.example.domain;\n"
                    "import javax.persistence.Entity;\n"
                    "@Entity\npublic class Product {}\n"
                ),
            },
            {
                "repoId": "legacy-example-monolith",
                "commitSha": sha_mono,
                "path": "src/main/java/org/pwte/example/domain/Category.java",
                "language": "java",
                "content": (
                    "package org.pwte.example.domain;\n"
                    "import javax.persistence.Entity;\n"
                    "@Entity\npublic class Category {}\n"
                ),
            },
            {
                "repoId": "legacy-example-monolith",
                "commitSha": sha_mono,
                "path": "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
                "language": "java",
                "content": (
                    "package org.pwte.example.service;\n"
                    "import org.pwte.example.domain.Product;\n"
                    "import javax.persistence.*;\n"
                    "public class CustomerOrderServicesImpl {\n"
                    "  @PersistenceContext EntityManager em;\n"
                    "  public Product loadProduct(int id) { return em.find(Product.class, id); }\n"
                    "  public Object dynamicLookup(String q) {\n"
                    "    return em.createQuery(q).getResultList();\n"
                    "  }\n"
                    "}\n"
                ),
            },
            {
                "repoId": "legacy-example-db2",
                "commitSha": sha_db2,
                "path": "createOrderDB.sql",
                "language": "sql",
                "content": (
                    "CONNECT TO ORDERDB;\n"
                    "CREATE TABLE PRODUCT (PRODUCT_ID INT NOT NULL);\n"
                    "CREATE TABLE CATEGORY (CAT_ID INT NOT NULL);\n"
                    "CREATE TABLE FAVORITES (FAV_ID INT NOT NULL);\n"
                ),
            },
            {
                "repoId": "legacy-example-frontend-dojo",
                "commitSha": sha_dojo,
                "path": "CustomerOrderServices/ejbModule/META-INF/persistence.xml",
                "language": "xml",
                "content": (
                    '<persistence><persistence-unit name="CustomerOrderServices">'
                    "<jta-data-source>jdbc/orderds</jta-data-source>"
                    "</persistence-unit></persistence>"
                ),
            },
        ]
        all_sources = [*catalog_sources, *mono_sources]

        def _mk_sym(repo: str, sha: str, path: str, kind: str, name: str, s: int, e: int):
            oid = sha256(f"{combined_snapshot}:{repo}:{path}:{name}".encode()).hexdigest()
            return SymbolObservationFact(
                schema_version="1.0.0",
                record_type="SymbolObservation",
                record_id=sha256(f"rec:{oid}".encode()).hexdigest(),
                snapshot_id=combined_snapshot,
                observation_id=oid,
                kind=kind,
                name=name,
                qualified_name=f"{path}::{name}",
                repo_id=repo,
                source_span=SourceSpan(
                    repo_id=repo, commit_sha=sha, path=path, start_line=s, end_line=e
                ),
            )

        comb_symbols = [
            *(
                fact.model_copy(
                    update={
                        "snapshot_id": combined_snapshot,
                        "record_id": sha256(
                            f"{combined_snapshot}:{fact.observation_id}".encode()
                        ).hexdigest(),
                    }
                )
                for fact in persisted_catalog_handoff.all_entities.values()
                if isinstance(fact, SymbolObservationFact)
            ),
            _mk_sym(
                "legacy-example-monolith",
                sha_mono,
                "src/main/java/org/pwte/example/domain/Product.java",
                "class",
                "Product",
                3,
                4,
            ),
            _mk_sym(
                "legacy-example-monolith",
                sha_mono,
                "src/main/java/org/pwte/example/domain/Category.java",
                "class",
                "Category",
                3,
                4,
            ),
            _mk_sym(
                "legacy-example-monolith",
                sha_mono,
                "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
                "method",
                ".loadProduct()",
                6,
                6,
            ),
            _mk_sym(
                "legacy-example-monolith",
                sha_mono,
                "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
                "method",
                ".dynamicLookup()",
                7,
                9,
            ),
        ]
        comb_entities = {s.record_id: s for s in comb_symbols}
        comb_handoff = RelationshipHandoffResult(
            snapshot_id=combined_snapshot,
            entity_count=len(comb_entities),
            relationship_count=0,
            all_entities=comb_entities,
            all_relationships={},
        )
        comb_ctx = build_graph_context(
            snapshot_id=combined_snapshot,
            entities=comb_entities,
            relationships={},
            sources=all_sources,
            project_id="legacy-example-stages",
            stage_id="step-06",
            has_run_metadata=True,
        )
        comb_db = extract_database_access(
            snapshot_id=combined_snapshot,
            sources=all_sources,
            entities=comb_entities,
        )

        writer = Neo4jPersistenceWriter(driver)
        try:
            writer.persist_handoff(comb_handoff, context=comb_ctx)
            writer.persist_database_access(comb_db)
            # Idempotent second write must create zero duplicates and preserve existing entities.
            writer.persist_database_access(comb_db)
            assert writer.load_entities(combined_snapshot) == comb_entities

            mono_db2_reads = writer.query_component_table_access(
                combined_snapshot,
                repo_id="legacy-example-monolith",
                datastore_kind="db2",
                access_kinds=["read"],
                table_canonical_name="product",
            )
            assert len(mono_db2_reads) == 1
            assert mono_db2_reads[0]["source_name"] == ".loadProduct()"
            assert mono_db2_reads[0]["datastore_host"] == "storefront-db2"
            assert mono_db2_reads[0]["database_name"] == "ORDERDB"
            assert any(
                "CustomerOrderServicesImpl.java#L6-L6" in loc
                for loc in mono_db2_reads[0]["evidence_locators"]
            )

            cat_pg_writes = writer.query_component_table_access(
                combined_snapshot,
                repo_id="legacy-example-catalog-service",
                datastore_kind="postgresql",
                access_kinds=["write"],
                table_canonical_name="product",
            )
            assert len(cat_pg_writes) == 1
            assert cat_pg_writes[0]["source_name"] == ".update()"
            assert cat_pg_writes[0]["datastore_host"] == "postgres"

            # Verify physical separation + cross-datastore duplication of Product tables.
            dup_rows, _, _ = driver.execute_query(
                "MATCH (ds:Datastore {snapshot_id: $snap, resolution_status: 'resolved'})"
                "-[:STORES]->(t:Table {canonical_name: 'product'}) "
                "RETURN ds.kind AS kind, t.table_id AS tid ORDER BY kind",
                snap=combined_snapshot,
                database_="neo4j",
            )
            assert [r["kind"] for r in dup_rows] == ["db2", "postgresql"]
            assert dup_rows[0]["tid"] != dup_rows[1]["tid"]

            # Verify unknown dynamic query, mapping-only Category, and unresolved Dojo binding.
            unk_rows, _, _ = driver.execute_query(
                "MATCH (sym:SymbolObservation {snapshot_id: $snap, name: '.dynamicLookup()'})"
                "-[r:UNKNOWN_DATABASE_ACCESS]->(ds:Datastore {kind: 'db2'}) "
                "RETURN r.access_kind AS akind, r.operations AS ops",
                snap=combined_snapshot,
                database_="neo4j",
            )
            assert len(unk_rows) == 1
            assert unk_rows[0]["akind"] == "unknown"

            dojo_rows, _, _ = driver.execute_query(
                "MATCH (cs:ComponentState {snapshot_id: $snap, "
                "repo_id: 'legacy-example-frontend-dojo'})-[r:BINDS_DATASTORE]->(ds:Datastore) "
                "RETURN r.resolution_status AS status, r.resolution_reason AS reason",
                snap=combined_snapshot,
                database_="neo4j",
            )
            assert [(r["status"], r["reason"]) for r in dojo_rows] == [
                ("unresolved", "unconfigured_jndi")
            ]
        finally:
            driver.execute_query(
                "MATCH (s:Snapshot {snapshot_id: $snap}) "
                "OPTIONAL MATCH (s)-[:RECORDED_BY]->(er:ExtractionRun) "
                "OPTIONAL MATCH (s)-[:HAS_COMPONENT]->(cs:ComponentState) "
                "OPTIONAL MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph) "
                "OPTIONAL MATCH (cg)-[:HAS_FILE]->(f:File) "
                "DETACH DELETE f, cg, cs, er, s",
                snap=combined_snapshot,
                database_="neo4j",
            )
            driver.execute_query(
                "MATCH (n) WHERE (n:Observation OR n:Table OR n:Datastore) "
                "AND n.snapshot_id = $snap DETACH DELETE n",
                snap=combined_snapshot,
                database_="neo4j",
            )
