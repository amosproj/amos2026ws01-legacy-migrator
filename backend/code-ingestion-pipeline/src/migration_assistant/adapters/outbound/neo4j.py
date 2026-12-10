"""Persist observation, relationship, and context facts and reconstruct them on read."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any, LiteralString, cast

from neo4j import Driver, ManagedTransaction

from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.sources import SourceFile
from shared_contracts.records import (
    ExternalSymbolObservationFact,
    GraphContext,
    RelationshipFact,
    SnapshotIdentity,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)

type EntityFact = (
    SymbolObservationFact | ExternalSymbolObservationFact | UnresolvedSymbolObservationFact
)

_FACT_TYPES: dict[LiteralString, type[EntityFact]] = {
    "SymbolObservation": SymbolObservationFact,
    "ExternalSymbolObservation": ExternalSymbolObservationFact,
    "UnresolvedSymbolObservation": UnresolvedSymbolObservationFact,
}

_CONTEXT_CONSTRAINTS: tuple[LiteralString, ...] = (
    "CREATE CONSTRAINT project_identity IF NOT EXISTS "
    "FOR (n:Project) REQUIRE n.project_id IS UNIQUE",
    "CREATE CONSTRAINT stage_identity IF NOT EXISTS FOR (n:Stage) REQUIRE n.stage_key IS UNIQUE",
    "CREATE CONSTRAINT snapshot_identity IF NOT EXISTS "
    "FOR (n:Snapshot) REQUIRE n.snapshot_id IS UNIQUE",
    "CREATE CONSTRAINT extraction_run_identity IF NOT EXISTS "
    "FOR (n:ExtractionRun) REQUIRE n.run_id IS UNIQUE",
    "CREATE CONSTRAINT component_identity IF NOT EXISTS "
    "FOR (n:Component) REQUIRE n.repo_id IS UNIQUE",
    "CREATE CONSTRAINT component_state_identity IF NOT EXISTS "
    "FOR (n:ComponentState) REQUIRE (n.snapshot_id, n.repo_id) IS UNIQUE",
    "CREATE CONSTRAINT code_graph_identity IF NOT EXISTS "
    "FOR (n:CodeGraph) REQUIRE (n.snapshot_id, n.repo_id) IS UNIQUE",
    "CREATE CONSTRAINT file_identity IF NOT EXISTS "
    "FOR (n:File) REQUIRE (n.snapshot_id, n.file_id) IS UNIQUE",
    "CREATE CONSTRAINT commit_identity IF NOT EXISTS "
    "FOR (n:Commit) REQUIRE (n.repo_id, n.commit_sha) IS UNIQUE",
    "CREATE CONSTRAINT evidence_identity IF NOT EXISTS "
    "FOR (n:Evidence) REQUIRE n.evidence_id IS UNIQUE",
)


class Neo4jPersistenceWriter:
    def __init__(self, driver: Driver) -> None:
        self.driver = driver

    def persist_handoff(
        self,
        handoff: RelationshipHandoffResult,
        *,
        context: GraphContext | None = None,
    ) -> None:
        """Atomically replace the observation and context subgraph for this snapshot."""
        grouped: dict[LiteralString, list[dict[str, Any]]] = {label: [] for label in _FACT_TYPES}
        for fact in handoff.all_entities.values():
            if fact.snapshot_id != handoff.snapshot_id:
                raise ValueError(
                    f"Entity {fact.record_id} is outside snapshot {handoff.snapshot_id}"
                )
            properties = fact.model_dump(exclude={"source_span"}, exclude_none=True)
            if isinstance(fact, SymbolObservationFact):
                properties.update(
                    {
                        f"span_{key}": value
                        for key, value in fact.source_span.model_dump(exclude_none=True).items()
                    }
                )
            grouped[fact.record_type].append(properties)

        relationships: list[dict[str, Any]] = []
        for fact in handoff.all_relationships.values():
            if fact.snapshot_id != handoff.snapshot_id:
                raise ValueError(
                    f"Relationship {fact.record_id} is outside snapshot {handoff.snapshot_id}"
                )
            properties = fact.model_dump(
                exclude={
                    "record_type",
                    "relationship_type",
                    "source_observation_id",
                    "target_observation_id",
                    "source_span",
                    "original_edge",
                },
                exclude_none=True,
            )
            if fact.source_span is not None:
                properties.update(
                    {
                        f"span_{key}": value
                        for key, value in fact.source_span.model_dump(exclude_none=True).items()
                    }
                )
            if fact.original_edge is not None:
                properties["original_edge_json"] = json.dumps(
                    fact.original_edge, ensure_ascii=False
                )
            relationships.append(
                {
                    "relationship_type": str(fact.relationship_type),
                    "source_observation_id": fact.source_observation_id,
                    "target_observation_id": fact.target_observation_id,
                    "properties": properties,
                }
            )

        resolved_context = context
        if resolved_context is None:
            resolved_context = build_graph_context(
                snapshot_id=handoff.snapshot_id,
                entities=handoff.all_entities,
                relationships=handoff.all_relationships,
                handoff_issue_count=len(handoff.issues),
                has_run_metadata=False,
            )
        elif resolved_context.snapshot_id != handoff.snapshot_id:
            raise ValueError(
                f"GraphContext snapshot {resolved_context.snapshot_id} does not match "
                f"handoff snapshot {handoff.snapshot_id}"
            )

        self.driver.execute_query(
            "CREATE CONSTRAINT observation_identity IF NOT EXISTS "
            "FOR (n:Observation) REQUIRE (n.snapshot_id, n.observation_id) IS UNIQUE",
            database_="neo4j",
        )
        for relationship_type in {row["relationship_type"] for row in relationships}:
            # Preserve literal backslashes through Cypher's Unicode-escape preprocessing.
            escaped_type = relationship_type.replace("\\", r"\u005C").replace("`", "``")
            # Constraint types require a quoted identifier; names and data remain parameters.
            query = cast(
                LiteralString,
                "CREATE CONSTRAINT $name IF NOT EXISTS "
                f"FOR ()-[r:`{escaped_type}`]-() REQUIRE r.record_id IS UNIQUE",
            )
            self.driver.execute_query(
                query,
                name=f"relationship_record_id_{sha256(relationship_type.encode()).hexdigest()}",
                database_="neo4j",
            )
        self._ensure_context_constraints()

        context_payload = _prepare_context_payload(resolved_context)
        with self.driver.session(database="neo4j") as session:
            session.execute_write(
                self._replace_snapshot,
                handoff.snapshot_id,
                grouped,
                relationships,
                context_payload,
            )

    def persist_context(self, context: GraphContext) -> None:
        """Idempotently write or associate extended context without deleting existing code facts."""
        self._ensure_context_constraints()
        context_payload = _prepare_context_payload(context)
        with self.driver.session(database="neo4j") as session:
            session.execute_write(self._merge_context_tx, context_payload)

    def associate_persisted_snapshot(
        self,
        snapshot_id: str,
        *,
        project_id: str | None = None,
        project_name: str | None = None,
        project_source: str | None = None,
        project_public_url: str | None = None,
        stage_id: str | None = None,
        ordinal: int | None = None,
        snapshot_identity: SnapshotIdentity | None = None,
        sources: Sequence[Mapping[str, Any] | SourceFile] = (),
        run_id: str | None = None,
        origin_overrides: Mapping[str, str] | None = None,
        migration_role_overrides: Mapping[str, str] | None = None,
    ) -> GraphContext:
        """Associate persisted Neo4j facts with extended project/component/snapshot context."""
        entities = self.load_entities(snapshot_id)
        relationships = self.load_relationships(snapshot_id)
        existing = self._read_existing_context_hints(snapshot_id)
        if not entities and not existing["has_snapshot"]:
            raise ValueError(f"Snapshot {snapshot_id} has no persisted observations in Neo4j")

        resolved_identity = snapshot_identity or existing["snapshot_identity"]
        resolved_project_id = project_id or existing["project_id"]
        resolved_project_name = project_name or existing["project_name"]
        resolved_project_source = project_source or existing["project_source"]
        resolved_project_url = project_public_url or existing["project_public_url"]
        resolved_stage_id = stage_id or existing["stage_id"]
        resolved_ordinal = ordinal if ordinal is not None else existing["ordinal"]
        resolved_run_id = run_id or f"reconciled:{snapshot_id}"

        context = build_graph_context(
            snapshot_id=snapshot_id,
            entities=entities,
            relationships=relationships,
            run_id=resolved_run_id,
            snapshot_identity=resolved_identity,
            sources=sources,
            project_id=resolved_project_id,
            project_name=resolved_project_name,
            project_source=resolved_project_source,
            project_public_url=resolved_project_url,
            stage_id=resolved_stage_id,
            ordinal=resolved_ordinal,
            origin_overrides=origin_overrides,
            migration_role_overrides=migration_role_overrides,
            has_run_metadata=False,
        )
        self.persist_context(context)
        return context

    def _ensure_context_constraints(self) -> None:
        for statement in _CONTEXT_CONSTRAINTS:
            self.driver.execute_query(statement, database_="neo4j")

    @staticmethod
    def _replace_snapshot(
        tx: ManagedTransaction,
        snapshot_id: str,
        grouped: dict[LiteralString, list[dict[str, Any]]],
        relationships: list[dict[str, Any]],
        context_payload: dict[str, Any],
    ) -> None:
        Neo4jPersistenceWriter._delete_snapshot_context(tx, snapshot_id)
        tx.run(
            "MATCH (:Observation {snapshot_id: $snapshot_id})-[r]->"
            "(:Observation {snapshot_id: $snapshot_id}) "
            "WHERE r.snapshot_id = $snapshot_id DELETE r",
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            "MATCH (n:Observation {snapshot_id: $snapshot_id}) DETACH DELETE n",
            snapshot_id=snapshot_id,
        ).consume()
        for label, entities in grouped.items():
            if entities:
                tx.run(
                    f"UNWIND $entities AS entity CREATE (n:Observation:{label}) SET n = entity",
                    entities=entities,
                ).consume()

        if relationships:
            missing = tx.run(
                "UNWIND $relationships AS relationship "
                "OPTIONAL MATCH (source:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.source_observation_id}) "
                "OPTIONAL MATCH (target:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.target_observation_id}) "
                "WITH relationship, source, target WHERE source IS NULL OR target IS NULL "
                "RETURN relationship.properties.record_id AS record_id, "
                "relationship.source_observation_id AS source_id, "
                "relationship.target_observation_id AS target_id, "
                "source IS NULL AS source_missing LIMIT 1",
                snapshot_id=snapshot_id,
                relationships=relationships,
            ).single()
            if missing is not None:
                role = "source" if missing["source_missing"] else "target"
                raise ValueError(
                    f"Relationship {missing['record_id']} missing {role} observation "
                    f"{missing[f'{role}_id']} in snapshot {snapshot_id}"
                )
            tx.run(
                "UNWIND $relationships AS relationship "
                "MATCH (source:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.source_observation_id}), "
                "(target:Observation {snapshot_id: $snapshot_id, "
                "observation_id: relationship.target_observation_id}) "
                "CREATE (source)-[r:$(relationship.relationship_type)]->(target) "
                "SET r = relationship.properties",
                snapshot_id=snapshot_id,
                relationships=relationships,
            ).consume()

        Neo4jPersistenceWriter._merge_context_tx(tx, context_payload)

    @staticmethod
    def _delete_snapshot_context(tx: ManagedTransaction, snapshot_id: str) -> None:
        tx.run(
            "MATCH (n) WHERE (n:ComponentState OR n:CodeGraph OR n:File) "
            "AND n.snapshot_id = $snapshot_id DETACH DELETE n",
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            "MATCH (s:Snapshot {snapshot_id: $snapshot_id})-[r:SCOPES|HAS_EVIDENCE]->() DELETE r",
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            "MATCH ()-[r:HAS_SNAPSHOT|SELECTS_SNAPSHOT {snapshot_id: $snapshot_id}]->"
            "(:Snapshot {snapshot_id: $snapshot_id}) DELETE r",
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            "MATCH (:Evidence)-[r:EVIDENCES {snapshot_id: $snapshot_id}]->"
            "(:Observation {snapshot_id: $snapshot_id}) DELETE r",
            snapshot_id=snapshot_id,
        ).consume()

    @staticmethod
    def _merge_context_tx(tx: ManagedTransaction, payload: dict[str, Any]) -> None:
        snapshot_id: str = payload["snapshot_id"]
        tx.run(
            "MERGE (s:Snapshot {snapshot_id: $snapshot_id}) SET s = $props",
            snapshot_id=snapshot_id,
            props=payload["snapshot_props"],
        ).consume()

        placeholder_run_id = f"snapshot-run:{snapshot_id}"
        if payload["run_id"] != placeholder_run_id:
            tx.run(
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id})-[r:RECORDED_BY]->"
                "(placeholder:ExtractionRun {run_id: $placeholder_id}) "
                "DELETE r "
                "WITH placeholder "
                "WHERE NOT (placeholder)<-[:RECORDED_BY]-() "
                "DELETE placeholder",
                snapshot_id=snapshot_id,
                placeholder_id=placeholder_run_id,
            ).consume()

        tx.run(
            "MERGE (er:ExtractionRun {run_id: $run_id}) "
            "SET er = $props "
            "WITH er "
            "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
            "MERGE (s)-[r:RECORDED_BY {snapshot_id: $snapshot_id}]->(er) "
            "SET r.run_id = $run_id",
            snapshot_id=snapshot_id,
            run_id=payload["run_id"],
            props=payload["run_props"],
        ).consume()

        if payload["project"] is not None:
            project = payload["project"]
            tx.run(
                "MERGE (p:Project {project_id: $project_id}) "
                "SET p += $props "
                "WITH p "
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
                "MERGE (p)-[r:HAS_SNAPSHOT {snapshot_id: $snapshot_id}]->(s) "
                "SET r.project_id = $project_id",
                snapshot_id=snapshot_id,
                project_id=project["project_id"],
                props=project["props"],
            ).consume()

        if payload["stage"] is not None:
            stage = payload["stage"]
            tx.run(
                "MERGE (st:Stage {stage_key: $stage_key}) "
                "SET st += $props "
                "WITH st "
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
                "MERGE (st)-[r:SELECTS_SNAPSHOT {snapshot_id: $snapshot_id}]->(s) "
                "SET r += $edge_props",
                snapshot_id=snapshot_id,
                stage_key=stage["stage_key"],
                props=stage["props"],
                edge_props=stage["edge_props"],
            ).consume()
            if payload["project"] is not None:
                tx.run(
                    "MATCH (p:Project {project_id: $project_id}), "
                    "(st:Stage {stage_key: $stage_key}) "
                    "MERGE (p)-[:HAS_STAGE]->(st)",
                    project_id=payload["project"]["project_id"],
                    stage_key=stage["stage_key"],
                ).consume()

        if payload["components"]:
            tx.run(
                "UNWIND $rows AS row "
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
                "MERGE (c:Component {repo_id: row.repo_id}) "
                "SET c += row.component_props "
                "MERGE (cs:ComponentState {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                "SET cs = row.state_props "
                "MERGE (s)-[hs:HAS_COMPONENT {snapshot_id: $snapshot_id}]->(cs) "
                "SET hs.repo_id = row.repo_id "
                "MERGE (cs)-[oc:OF_COMPONENT {snapshot_id: $snapshot_id}]->(c) "
                "SET oc.repo_id = row.repo_id",
                snapshot_id=snapshot_id,
                rows=payload["components"],
            ).consume()

            commits = [row for row in payload["components"] if row["commit_sha"] is not None]
            if commits:
                tx.run(
                    "UNWIND $rows AS row "
                    "MATCH (cs:ComponentState {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                    "MERGE (cm:Commit {repo_id: row.repo_id, commit_sha: row.commit_sha}) "
                    "SET cm += row.commit_props "
                    "MERGE (cs)-[ac:AT_COMMIT {snapshot_id: $snapshot_id}]->(cm) "
                    "SET ac.repo_id = row.repo_id, ac.commit_sha = row.commit_sha",
                    snapshot_id=snapshot_id,
                    rows=commits,
                ).consume()

        if payload["code_graphs"]:
            tx.run(
                "UNWIND $rows AS row "
                "MATCH (cs:ComponentState {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                "MERGE (cg:CodeGraph {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                "SET cg = row.props "
                "MERGE (cs)-[hc:HAS_CODE_GRAPH {snapshot_id: $snapshot_id}]->(cg) "
                "SET hc.repo_id = row.repo_id",
                snapshot_id=snapshot_id,
                rows=payload["code_graphs"],
            ).consume()

            tx.run(
                "UNWIND $rows AS row "
                "MATCH (cg:CodeGraph {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                "UNWIND row.member_observation_ids AS obs_id "
                "MATCH (o:Observation {snapshot_id: $snapshot_id, observation_id: obs_id}) "
                "MERGE (cg)-[:HAS_MEMBER {snapshot_id: $snapshot_id}]->(o)",
                snapshot_id=snapshot_id,
                rows=[row for row in payload["code_graphs"] if row["member_observation_ids"]],
            ).consume()

        if payload["files"]:
            tx.run(
                "UNWIND $rows AS row "
                "MATCH (cg:CodeGraph {snapshot_id: $snapshot_id, repo_id: row.repo_id}) "
                "MERGE (f:File {snapshot_id: $snapshot_id, file_id: row.file_id}) "
                "SET f = row.props "
                "MERGE (cg)-[hf:HAS_FILE {snapshot_id: $snapshot_id}]->(f) "
                "SET hf.file_id = row.file_id",
                snapshot_id=snapshot_id,
                rows=payload["files"],
            ).consume()

            file_commits = [row for row in payload["files"] if row["commit_sha"] is not None]
            if file_commits:
                tx.run(
                    "UNWIND $rows AS row "
                    "MATCH (f:File {snapshot_id: $snapshot_id, file_id: row.file_id}) "
                    "MERGE (cm:Commit {repo_id: row.repo_id, commit_sha: row.commit_sha}) "
                    "MERGE (f)-[ac:AT_COMMIT {snapshot_id: $snapshot_id}]->(cm) "
                    "SET ac.commit_sha = row.commit_sha",
                    snapshot_id=snapshot_id,
                    rows=file_commits,
                ).consume()

            tx.run(
                "MATCH (f:File {snapshot_id: $snapshot_id}), "
                "(o:Observation {snapshot_id: $snapshot_id}) "
                "WHERE coalesce(o.kind, '') <> 'file' AND ("
                "  (o.span_repo_id = f.repo_id AND o.span_path = f.path) "
                "  OR (o.repo_id = f.repo_id AND o.source_file = f.path)"
                ") "
                "MERGE (f)-[:DECLARES {snapshot_id: $snapshot_id}]->(o)",
                snapshot_id=snapshot_id,
            ).consume()

        tx.run(
            "MATCH (s:Snapshot {snapshot_id: $snapshot_id}), "
            "(o:Observation {snapshot_id: $snapshot_id}) "
            "MERGE (s)-[:SCOPES {snapshot_id: $snapshot_id}]->(o)",
            snapshot_id=snapshot_id,
        ).consume()

        if payload["evidences"]:
            tx.run(
                "UNWIND $rows AS row "
                "MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
                "MERGE (ev:Evidence {evidence_id: row.evidence_id}) "
                "SET ev += row.props "
                "MERGE (s)-[he:HAS_EVIDENCE {snapshot_id: $snapshot_id}]->(ev) "
                "SET he.evidence_id = row.evidence_id",
                snapshot_id=snapshot_id,
                rows=payload["evidences"],
            ).consume()

            obs_links = [
                {"evidence_id": row["evidence_id"], "observation_id": obs_id}
                for row in payload["evidences"]
                for obs_id in row["observation_ids"]
            ]
            if obs_links:
                tx.run(
                    "UNWIND $links AS link "
                    "MATCH (ev:Evidence {evidence_id: link.evidence_id}), "
                    "(o:Observation {snapshot_id: $snapshot_id, "
                    "observation_id: link.observation_id}) "
                    "MERGE (ev)-[e:EVIDENCES {snapshot_id: $snapshot_id}]->(o) "
                    "SET e.evidence_id = link.evidence_id",
                    snapshot_id=snapshot_id,
                    links=obs_links,
                ).consume()

            file_links = [
                {"evidence_id": row["evidence_id"], "file_id": file_id}
                for row in payload["evidences"]
                for file_id in row["file_ids"]
            ]
            if file_links:
                tx.run(
                    "UNWIND $links AS link "
                    "MATCH (f:File {snapshot_id: $snapshot_id, file_id: link.file_id}), "
                    "(ev:Evidence {evidence_id: link.evidence_id}) "
                    "MERGE (f)-[he:HAS_EVIDENCE {snapshot_id: $snapshot_id}]->(ev) "
                    "SET he.evidence_id = link.evidence_id",
                    snapshot_id=snapshot_id,
                    links=file_links,
                ).consume()

            comp_links = [
                {"evidence_id": row["evidence_id"], "repo_id": repo_id}
                for row in payload["evidences"]
                for repo_id in row["component_repo_ids"]
            ]
            if comp_links:
                tx.run(
                    "UNWIND $links AS link "
                    "MATCH (cs:ComponentState {snapshot_id: $snapshot_id, repo_id: link.repo_id}), "
                    "(ev:Evidence {evidence_id: link.evidence_id}) "
                    "MERGE (cs)-[he:HAS_EVIDENCE {snapshot_id: $snapshot_id}]->(ev) "
                    "SET he.evidence_id = link.evidence_id",
                    snapshot_id=snapshot_id,
                    links=comp_links,
                ).consume()

            rel_links = [
                {"evidence_id": row["evidence_id"], "record_id": rel_id}
                for row in payload["evidences"]
                for rel_id in row["relationship_record_ids"]
            ]
            if rel_links:
                tx.run(
                    "UNWIND $links AS link "
                    "MATCH (ev:Evidence {evidence_id: link.evidence_id}), "
                    "(src:Observation {snapshot_id: $snapshot_id})-"
                    "[r {record_id: link.record_id, snapshot_id: $snapshot_id}]->"
                    "(:Observation {snapshot_id: $snapshot_id}) "
                    "MERGE (ev)-[e:EVIDENCES {snapshot_id: $snapshot_id}]->(src) "
                    "SET e.evidence_id = link.evidence_id",
                    snapshot_id=snapshot_id,
                    links=rel_links,
                ).consume()

    def _read_existing_context_hints(self, snapshot_id: str) -> dict[str, Any]:
        records, _, _ = self.driver.execute_query(
            "OPTIONAL MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
            "OPTIONAL MATCH (p:Project)-[:HAS_SNAPSHOT]->(s) "
            "OPTIONAL MATCH (st:Stage)-[:SELECTS_SNAPSHOT]->(s) "
            "RETURN properties(s) AS snapshot, properties(p) AS project, "
            "properties(st) AS stage LIMIT 1",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        row = records[0] if records else {}
        snap = row.get("snapshot") if isinstance(row, Mapping) else None
        proj = row.get("project") if isinstance(row, Mapping) else None
        stage = row.get("stage") if isinstance(row, Mapping) else None

        snapshot_identity: SnapshotIdentity | None = None
        if isinstance(snap, Mapping) and snap.get("snapshot_identity_json"):
            snapshot_identity = SnapshotIdentity.model_validate_json(
                str(snap["snapshot_identity_json"])
            )
        return {
            "has_snapshot": snap is not None,
            "snapshot_identity": snapshot_identity,
            "project_id": proj.get("project_id") if isinstance(proj, Mapping) else None,
            "project_name": proj.get("name") if isinstance(proj, Mapping) else None,
            "project_source": proj.get("source") if isinstance(proj, Mapping) else None,
            "project_public_url": proj.get("public_url") if isinstance(proj, Mapping) else None,
            "stage_id": stage.get("stage_id") if isinstance(stage, Mapping) else None,
            "ordinal": stage.get("ordinal") if isinstance(stage, Mapping) else None,
        }

    def load_snapshot_context(self, snapshot_id: str) -> dict[str, Any]:
        """Read persisted project, stage, snapshot, component, file, and evidence context."""
        summary_rows, _, _ = self.driver.execute_query(
            "OPTIONAL MATCH (s:Snapshot {snapshot_id: $snapshot_id}) "
            "OPTIONAL MATCH (p:Project)-[:HAS_SNAPSHOT]->(s) "
            "OPTIONAL MATCH (st:Stage)-[:SELECTS_SNAPSHOT]->(s) "
            "OPTIONAL MATCH (s)-[:RECORDED_BY]->(er:ExtractionRun) "
            "RETURN properties(s) AS snapshot, properties(p) AS project, "
            "collect(DISTINCT properties(st)) AS stages, "
            "collect(DISTINCT properties(er)) AS extraction_runs",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        base = summary_rows[0] if summary_rows else {}
        snapshot_props = base["snapshot"] if base and base["snapshot"] is not None else None
        project_props = base["project"] if base and base["project"] is not None else None
        stages = [item for item in (base["stages"] if base else []) if item]
        runs = [item for item in (base["extraction_runs"] if base else []) if item]

        comp_rows, _, _ = self.driver.execute_query(
            "MATCH (:Snapshot {snapshot_id: $snapshot_id})-[:HAS_COMPONENT]->"
            "(cs:ComponentState)-[:OF_COMPONENT]->(c:Component) "
            "OPTIONAL MATCH (cs)-[:AT_COMMIT]->(cm:Commit) "
            "OPTIONAL MATCH (cs)-[:HAS_CODE_GRAPH]->(cg:CodeGraph) "
            "OPTIONAL MATCH (cg)-[:HAS_FILE]->(f:File) "
            "RETURN properties(c) AS component, properties(cs) AS component_state, "
            "properties(cm) AS commit, properties(cg) AS code_graph, "
            "collect(DISTINCT properties(f)) AS files "
            "ORDER BY c.repo_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        components = [
            {
                "component": row["component"],
                "component_state": row["component_state"],
                "commit": row["commit"],
                "code_graph": row["code_graph"],
                "files": sorted(
                    (f for f in row["files"] if f),
                    key=lambda item: item["path"],
                ),
            }
            for row in comp_rows
        ]

        ev_rows, _, _ = self.driver.execute_query(
            "MATCH (:Snapshot {snapshot_id: $snapshot_id})-[:HAS_EVIDENCE]->(ev:Evidence) "
            "RETURN properties(ev) AS evidence ORDER BY ev.evidence_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        count_rows, _, _ = self.driver.execute_query(
            "OPTIONAL MATCH (:Snapshot {snapshot_id: $snapshot_id})-[sc:SCOPES]->(:Observation) "
            "WITH count(DISTINCT sc) AS scoped "
            "OPTIONAL MATCH (:CodeGraph {snapshot_id: $snapshot_id})"
            "-[hm:HAS_MEMBER]->(:Observation) "
            "WITH scoped, count(DISTINCT hm) AS members "
            "OPTIONAL MATCH (:File {snapshot_id: $snapshot_id})-[dc:DECLARES]->(:Observation) "
            "WITH scoped, members, count(DISTINCT dc) AS declared "
            "OPTIONAL MATCH (:Evidence)-[evr:EVIDENCES {snapshot_id: $snapshot_id}]->"
            "(:Observation) "
            "RETURN scoped, members, declared, count(DISTINCT evr) AS evidence_links",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        counts = dict(count_rows[0]) if count_rows else {}
        return {
            "snapshot": snapshot_props,
            "project": project_props,
            "stages": stages,
            "extraction_runs": runs,
            "components": components,
            "evidences": [row["evidence"] for row in ev_rows],
            "counts": counts,
        }

    def load_entities(self, snapshot_id: str) -> dict[str, EntityFact]:
        """Read one snapshot into the same fact dictionary shape as all_entities."""
        records, _, _ = self.driver.execute_query(
            "MATCH (n:Observation {snapshot_id: $snapshot_id}) "
            "RETURN properties(n) AS properties ORDER BY n.record_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        entities = {}
        for record in records:
            properties = record["properties"]
            values = {
                key: value for key, value in properties.items() if not key.startswith("span_")
            }
            if values["record_type"] == "SymbolObservation":
                values["source_span"] = {
                    key.removeprefix("span_"): value
                    for key, value in properties.items()
                    if key.startswith("span_")
                }
            fact = _FACT_TYPES[values["record_type"]].model_validate(values)
            entities[fact.record_id] = fact
        return entities

    def load_relationships(self, snapshot_id: str) -> dict[str, RelationshipFact]:
        """Reconstruct one snapshot's relationship facts from edges and their endpoints."""
        records, _, _ = self.driver.execute_query(
            "MATCH (source:Observation {snapshot_id: $snapshot_id})-[r]->"
            "(target:Observation {snapshot_id: $snapshot_id}) "
            "WHERE r.snapshot_id = $snapshot_id "
            "RETURN properties(r) AS properties, type(r) AS relationship_type, "
            "source.observation_id AS source_id, target.observation_id AS target_id "
            "ORDER BY r.record_id",
            snapshot_id=snapshot_id,
            database_="neo4j",
        )
        relationships = {}
        for record in records:
            properties = record["properties"]
            values = {
                key: value
                for key, value in properties.items()
                if not key.startswith("span_") and key != "original_edge_json"
            }
            values.update(
                relationship_type=record["relationship_type"],
                source_observation_id=record["source_id"],
                target_observation_id=record["target_id"],
            )
            span = {
                key.removeprefix("span_"): value
                for key, value in properties.items()
                if key.startswith("span_")
            }
            if span:
                values["source_span"] = span
            if "original_edge_json" in properties:
                values["original_edge"] = json.loads(properties["original_edge_json"])
            fact = RelationshipFact.model_validate(values)
            relationships[fact.record_id] = fact
        return relationships


def _prepare_context_payload(context: GraphContext) -> dict[str, Any]:
    """Flatten GraphContext into Neo4j-primitive property maps."""
    cov = context.coverage
    snapshot_props: dict[str, Any] = {
        "snapshot_id": context.snapshot_id,
        "analysis_id": context.analysis_id,
        "schema_version": context.schema_version,
        "coverage_status": cov.status,
        "missing_context": list(context.missing_context),
    }
    if context.project is not None:
        snapshot_props["project_id"] = context.project.project_id
    if context.stage is not None:
        snapshot_props["stage_id"] = context.stage.stage_id
    if context.snapshot_identity is not None:
        ident = context.snapshot_identity
        snapshot_props.update(
            {
                "source_snapshot_id": ident.source_snapshot_id,
                "extractor_set_digest": ident.extractor_set_digest,
                "extraction_config_digest": ident.extraction_config_digest,
                "extraction_config_json": json.dumps(ident.extraction_config, ensure_ascii=False),
                "extractors_json": json.dumps(
                    [ext.model_dump(by_alias=True) for ext in ident.extractors],
                    ensure_ascii=False,
                ),
                "snapshot_identity_json": ident.model_dump_json(by_alias=True),
            }
        )

    run_props: dict[str, Any] = {
        "run_id": context.run_id,
        "snapshot_id": context.snapshot_id,
        "status": "reconciled"
        if "extraction_run_metadata" in context.missing_context
        else ("completed" if cov.status == "complete" else "partial"),
        "coverage_status": cov.status,
        "covered_file_count": cov.covered_file_count,
        "entity_count": cov.entity_count,
        "symbol_count": cov.symbol_count,
        "external_symbol_count": cov.external_symbol_count,
        "unresolved_symbol_count": cov.unresolved_symbol_count,
        "relationship_count": cov.relationship_count,
        "relationship_issue_count": cov.relationship_issue_count,
        "handoff_issue_count": cov.handoff_issue_count,
        "missing_context": list(context.missing_context),
    }
    if cov.selected_file_count is not None:
        run_props["selected_file_count"] = cov.selected_file_count
    if cov.uncovered_file_count is not None:
        run_props["uncovered_file_count"] = cov.uncovered_file_count
    if cov.skipped_file_count is not None:
        run_props["skipped_file_count"] = cov.skipped_file_count
    if cov.loaded_by_language:
        run_props["loaded_by_language_json"] = json.dumps(
            cov.loaded_by_language, ensure_ascii=False
        )
    if cov.skipped_by_reason:
        run_props["skipped_by_reason_json"] = json.dumps(cov.skipped_by_reason, ensure_ascii=False)
    if cov.failed_sources:
        run_props["failed_sources_json"] = json.dumps(cov.failed_sources, ensure_ascii=False)
    if cov.uncovered_files:
        run_props["uncovered_files_json"] = json.dumps(cov.uncovered_files, ensure_ascii=False)

    project_row = None
    if context.project is not None:
        project_props = {
            k: v
            for k, v in {
                "project_id": context.project.project_id,
                "name": context.project.name,
                "source": context.project.source,
                "public_url": context.project.public_url,
            }.items()
            if v is not None
        }
        project_row = {"project_id": context.project.project_id, "props": project_props}

    stage_row = None
    if context.stage is not None:
        st = context.stage
        stage_props = {
            k: v
            for k, v in {
                "stage_key": st.stage_key,
                "stage_id": st.stage_id,
                "step_id": st.step_id,
                "project_id": st.project_id,
                "ordinal": st.ordinal,
            }.items()
            if v is not None
        }
        edge_props = {
            k: v
            for k, v in {
                "stage_id": st.stage_id,
                "step_id": st.step_id,
                "ordinal": st.ordinal,
                "umbrella_ref": st.umbrella_ref,
                "umbrella_commit_sha": st.umbrella_commit_sha,
            }.items()
            if v is not None
        }
        stage_row = {"stage_key": st.stage_key, "props": stage_props, "edge_props": edge_props}

    components = []
    for comp in context.components:
        comp_props = {
            k: v
            for k, v in {
                "repo_id": comp.repo_id,
                "key": comp.repo_id,
                "name": comp.repo_id,
                "public_url": comp.public_url,
                "project_id": context.project.project_id if context.project else None,
            }.items()
            if v is not None
        }
        state_props = {
            k: v
            for k, v in {
                "component_state_id": f"{context.snapshot_id}:{comp.repo_id}",
                "snapshot_id": context.snapshot_id,
                "repo_id": comp.repo_id,
                "commit_sha": comp.commit_sha,
                "ref": comp.ref,
                "origin": comp.origin,
                "migration_role": comp.migration_role,
                "public_url": comp.public_url,
                "selected_file_count": comp.selected_file_count,
                "covered_file_count": comp.covered_file_count,
                "uncovered_file_count": comp.uncovered_file_count,
                "symbol_count": comp.symbol_count,
                "unresolved_symbol_count": comp.unresolved_symbol_count,
                "coverage_status": comp.coverage_status,
                "missing_context": list(comp.missing_context),
            }.items()
            if v is not None
        }
        commit_props = {
            k: v
            for k, v in {
                "commit_id": f"{comp.repo_id}@{comp.commit_sha}" if comp.commit_sha else None,
                "repo_id": comp.repo_id,
                "commit_sha": comp.commit_sha,
                "ref": comp.ref,
                "public_url": (
                    f"{comp.public_url}/commit/{comp.commit_sha}"
                    if comp.public_url and comp.commit_sha
                    else None
                ),
            }.items()
            if v is not None
        }
        components.append(
            {
                "repo_id": comp.repo_id,
                "commit_sha": comp.commit_sha,
                "component_props": comp_props,
                "state_props": state_props,
                "commit_props": commit_props,
            }
        )

    code_graphs = [
        {
            "repo_id": cg.repo_id,
            "member_observation_ids": list(cg.member_observation_ids),
            "props": {
                k: v
                for k, v in {
                    "record_id": cg.record_id,
                    "snapshot_id": context.snapshot_id,
                    "repo_id": cg.repo_id,
                    "commit_sha": cg.commit_sha,
                    "extractor_name": cg.extractor.name,
                    "extractor_version": cg.extractor.version,
                    "member_observation_count": len(cg.member_observation_ids),
                    "file_observation_count": len(cg.file_observation_ids),
                }.items()
                if v is not None
            },
        }
        for cg in context.code_graphs
    ]

    files = []
    for f_ctx in context.files:
        f_props: dict[str, Any] = {
            k: v
            for k, v in {
                "file_id": f_ctx.file_id,
                "snapshot_id": context.snapshot_id,
                "repo_id": f_ctx.repo_id,
                "path": f_ctx.path,
                "name": f_ctx.name,
                "commit_sha": f_ctx.commit_sha,
                "language": f_ctx.language,
                "size_bytes": f_ctx.size_bytes,
                "content_sha256": f_ctx.content_sha256,
                "public_url": f_ctx.public_url,
                "github_url": f_ctx.github_url,
                "extraction_status": f_ctx.extraction_status,
                "symbol_count": f_ctx.symbol_count,
            }.items()
            if v is not None
        }
        if f_ctx.source_span is not None:
            f_props.update(
                {
                    f"span_{key}": value
                    for key, value in f_ctx.source_span.model_dump(exclude_none=True).items()
                }
            )
        files.append(
            {
                "file_id": f_ctx.file_id,
                "repo_id": f_ctx.repo_id,
                "commit_sha": f_ctx.commit_sha,
                "props": f_props,
            }
        )

    evidences = [
        {
            "evidence_id": ev.evidence_id,
            "observation_ids": list(ev.observation_ids),
            "file_ids": list(ev.file_ids),
            "component_repo_ids": list(ev.component_repo_ids),
            "relationship_record_ids": list(ev.relationship_record_ids),
            "props": {
                k: v
                for k, v in {
                    "evidence_id": ev.evidence_id,
                    "kind": ev.kind,
                    "locator": ev.locator,
                    "repo_id": ev.repo_id,
                    "commit_sha": ev.commit_sha,
                    "path": ev.path,
                    "start_line": ev.start_line,
                    "end_line": ev.end_line,
                    "start_column": ev.start_column,
                    "end_column": ev.end_column,
                    "github_url": ev.github_url,
                }.items()
                if v is not None
            },
        }
        for ev in context.evidences
    ]

    return {
        "snapshot_id": context.snapshot_id,
        "run_id": context.run_id,
        "snapshot_props": snapshot_props,
        "run_props": run_props,
        "project": project_row,
        "stage": stage_row,
        "components": components,
        "code_graphs": code_graphs,
        "files": files,
        "evidences": evidences,
    }
