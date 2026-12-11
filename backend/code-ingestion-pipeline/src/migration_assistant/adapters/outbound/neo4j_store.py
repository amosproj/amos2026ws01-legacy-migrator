"""Lightweight, zero-dependency Neo4j OGM/store primitives over the official driver."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, LiteralString, cast

from neo4j import Driver, ManagedTransaction

from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import GraphNodeType, RelationshipType

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
OBSERVATION_LABEL = "Observation"

type PropMap = Mapping[str, Any] | Mapping[GraphKey, Any]
type StrMap = (
    Mapping[str, str]
    | Mapping[GraphKey, str]
    | Mapping[GraphKey, GraphKey]
    | Mapping[str, GraphKey]
)


def _ident(value: str, kind: str = "identifier") -> str:
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Unsafe Neo4j {kind}: {value!r}")
    return value


def _escape_rel_type(rel_type: str) -> str:
    return rel_type.replace("\\", r"\u005C").replace("`", "``")


def _prop_map(
    prefix: str,
    keys: Sequence[str],
    *,
    fixed: PropMap | None = None,
    row_var: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Render a Cypher property map `{k: ...}` and collect any bound parameter values."""
    fixed_values: dict[str, Any] = {str(k): v for k, v in (fixed or {}).items()}
    parts: list[str] = []
    params: dict[str, Any] = {}
    for key in keys:
        _ident(key, "property")
        if key in fixed_values:
            param_name = f"{prefix}_{key}"
            parts.append(f"{key}: ${param_name}")
            params[param_name] = fixed_values[key]
        elif row_var is not None:
            parts.append(f"{key}: {row_var}.{key}")
        else:
            raise ValueError(f"Missing value source for key {key!r}")
    return "{ " + ", ".join(parts) + " }" if parts else "", params


def _value_map(prefix: str, values: PropMap) -> tuple[str, dict[str, Any]]:
    parts: list[str] = []
    params: dict[str, Any] = {}
    for key, value in values.items():
        _ident(key, "property")
        param_name = f"{prefix}_{key}"
        parts.append(f"{key}: ${param_name}")
        params[param_name] = value
    return "{ " + ", ".join(parts) + " }" if parts else "", params


@dataclass(frozen=True)
class UniqueConstraint:
    """Declarative Neo4j node uniqueness constraint."""

    name: str
    label: str
    properties: tuple[str, ...]

    def to_cypher(self) -> LiteralString:
        name = _ident(self.name, "constraint name")
        label = _ident(self.label, "node label")
        props = ", ".join(f"n.{_ident(prop, 'property')}" for prop in self.properties)
        target = f"({props})" if len(self.properties) > 1 else props
        return cast(
            LiteralString,
            f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE {target} IS UNIQUE",
        )


@dataclass(frozen=True)
class NodeModel:
    """Declarative Neo4j node schema with its unique key properties."""

    label: str
    key_fields: tuple[str, ...]


@dataclass(frozen=True)
class EdgeModel:
    """Declarative Neo4j relationship schema between two NodeModels."""

    rel_type: str
    source: NodeModel
    target: NodeModel
    edge_keys: tuple[str, ...] = ()


class Neo4jGraphStore:
    """High-level OGM-style persistence primitives for Neo4j transactions and reads."""

    def __init__(self, driver: Driver, *, database: str = "neo4j") -> None:
        self.driver = driver
        self.database = database

    def ensure_constraints(self, constraints: Sequence[UniqueConstraint]) -> None:
        for constraint in constraints:
            self.driver.execute_query(constraint.to_cypher(), database_=self.database)

    def ensure_relationship_record_constraints(self, relationship_types: Iterable[str]) -> None:
        rec_id = GraphKey.RECORD_ID
        for relationship_type in sorted(set(relationship_types)):
            escaped_type = _escape_rel_type(relationship_type)
            query = cast(
                LiteralString,
                "CREATE CONSTRAINT $name IF NOT EXISTS "
                f"FOR ()-[r:`{escaped_type}`]-() REQUIRE r.{rec_id} IS UNIQUE",
            )
            self.driver.execute_query(
                query,
                name=f"relationship_record_id_{sha256(relationship_type.encode()).hexdigest()}",
                database_=self.database,
            )

    def query_all(self, query: LiteralString, **params: Any) -> list[Any]:
        records, _, _ = self.driver.execute_query(query, database_=self.database, **params)
        return list(records)

    def query_one(self, query: LiteralString, **params: Any) -> Any | None:
        records = self.query_all(query, **params)
        return records[0] if records else None

    def find_nodes(
        self,
        model: NodeModel,
        *,
        where: PropMap,
        order_by: str | None = None,
    ) -> list[dict[str, Any]]:
        label = _ident(model.label, "node label")
        match_clause, params = _value_map("w", where)
        order_clause = f" ORDER BY n.{_ident(order_by, 'property')}" if order_by else ""
        query = cast(
            LiteralString,
            f"MATCH (n:{label} {match_clause}) RETURN properties(n) AS properties{order_clause}",
        )
        return [dict(row["properties"]) for row in self.query_all(query, **params)]

    def find_edges(
        self,
        *,
        endpoint_label: str,
        snapshot_id: str,
        order_by: str = GraphKey.RECORD_ID,
    ) -> list[dict[str, Any]]:
        label = _ident(endpoint_label, "node label")
        order_prop = _ident(order_by, "property")
        snap_k = GraphKey.SNAPSHOT_ID
        obs_k = GraphKey.OBSERVATION_ID
        query = cast(
            LiteralString,
            f"MATCH (source:{label} {{{snap_k}: $snapshot_id}})-[r]->"
            f"(target:{label} {{{snap_k}: $snapshot_id}}) "
            f"WHERE r.{snap_k} = $snapshot_id "
            "RETURN properties(r) AS properties, type(r) AS relationship_type, "
            f"source.{obs_k} AS source_id, target.{obs_k} AS target_id "
            f"ORDER BY r.{order_prop}",
        )
        return [dict(row) for row in self.query_all(query, snapshot_id=snapshot_id)]

    @staticmethod
    def merge_node(
        tx: ManagedTransaction,
        model: NodeModel,
        *,
        key_values: PropMap,
        props: PropMap,
        replace_props: bool = True,
    ) -> None:
        label = _ident(model.label, "node label")
        key_clause, params = _prop_map("k", model.key_fields, fixed=key_values)
        op = "=" if replace_props else "+="
        query = cast(
            LiteralString,
            f"MERGE (n:{label} {key_clause}) SET n {op} $props",
        )
        tx.run(query, props=dict(props), **params).consume()

    @staticmethod
    def merge_nodes(
        tx: ManagedTransaction,
        model: NodeModel,
        rows: Sequence[PropMap],
        *,
        fixed_keys: PropMap | None = None,
        props_field: str = "props",
        replace_props: bool = True,
    ) -> None:
        if not rows:
            return
        label = _ident(model.label, "node label")
        _ident(props_field, "row field")
        key_clause, params = _prop_map("f", model.key_fields, fixed=fixed_keys, row_var="row")
        op = "=" if replace_props else "+="
        query = cast(
            LiteralString,
            f"UNWIND $rows AS row MERGE (n:{label} {key_clause}) SET n {op} row.{props_field}",
        )
        tx.run(query, rows=list(rows), **params).consume()

    @staticmethod
    def merge_edge(
        tx: ManagedTransaction,
        edge: EdgeModel,
        *,
        source_values: PropMap,
        target_values: PropMap,
        edge_values: PropMap | None = None,
        props: PropMap | None = None,
    ) -> None:
        rel_type = _ident(edge.rel_type, "relationship type")
        src_label = _ident(edge.source.label, "node label")
        dst_label = _ident(edge.target.label, "node label")
        src_map, src_params = _prop_map("s", edge.source.key_fields, fixed=source_values)
        dst_map, dst_params = _prop_map("t", edge.target.key_fields, fixed=target_values)
        edge_map, edge_params = _prop_map("e", edge.edge_keys, fixed=edge_values)
        rel_pattern = f"[r:{rel_type} {edge_map}]" if edge_map else f"[r:{rel_type}]"
        set_clause = " SET r += $props" if props else ""
        query = cast(
            LiteralString,
            f"MATCH (src:{src_label} {src_map}), (dst:{dst_label} {dst_map}) "
            f"MERGE (src)-{rel_pattern}->(dst){set_clause}",
        )
        tx.run(
            query,
            **src_params,
            **dst_params,
            **edge_params,
            **({"props": dict(props)} if props else {}),
        ).consume()

    @staticmethod
    def merge_edges(
        tx: ManagedTransaction,
        edge: EdgeModel,
        rows: Sequence[PropMap],
        *,
        fixed_source: PropMap | None = None,
        fixed_target: PropMap | None = None,
        fixed_edge: PropMap | None = None,
        source_field_map: StrMap | None = None,
        target_field_map: StrMap | None = None,
        props_from_row: StrMap | None = None,
    ) -> None:
        if not rows:
            return
        rel_type = _ident(edge.rel_type, "relationship type")
        src_label = _ident(edge.source.label, "node label")
        dst_label = _ident(edge.target.label, "node label")

        src_map, src_params = _prop_map_mapped(
            "fs", edge.source.key_fields, fixed=fixed_source or {}, field_map=source_field_map or {}
        )
        dst_map, dst_params = _prop_map_mapped(
            "ft", edge.target.key_fields, fixed=fixed_target or {}, field_map=target_field_map or {}
        )
        edge_map, edge_params = _prop_map_mapped(
            "fe", edge.edge_keys, fixed=fixed_edge or {}, field_map={}
        )
        rel_pattern = f"[r:{rel_type} {edge_map}]" if edge_map else f"[r:{rel_type}]"

        set_parts: list[str] = []
        for prop, row_field in (props_from_row or {}).items():
            set_parts.append(f"r.{_ident(prop, 'property')} = row.{_ident(row_field, 'row field')}")
        set_clause = (" SET " + ", ".join(set_parts)) if set_parts else ""

        query = cast(
            LiteralString,
            f"UNWIND $rows AS row "
            f"MATCH (src:{src_label} {src_map}), (dst:{dst_label} {dst_map}) "
            f"MERGE (src)-{rel_pattern}->(dst){set_clause}",
        )
        tx.run(query, rows=list(rows), **src_params, **dst_params, **edge_params).consume()

    @staticmethod
    def create_labeled_nodes(
        tx: ManagedTransaction,
        base_label: str,
        sub_label: str,
        entities: Sequence[Mapping[str, Any]],
    ) -> None:
        if not entities:
            return
        base = _ident(base_label, "node label")
        sub = _ident(sub_label, "node label")
        query = cast(
            LiteralString,
            f"UNWIND $entities AS entity CREATE (n:{base}:{sub}) SET n = entity",
        )
        tx.run(query, entities=list(entities)).consume()

    @staticmethod
    def create_dynamic_relationships(
        tx: ManagedTransaction,
        endpoint_label: str,
        snapshot_id: str,
        relationships: Sequence[Mapping[str, Any]],
    ) -> None:
        if not relationships:
            return
        label = _ident(endpoint_label, "node label")
        snap_k = GraphKey.SNAPSHOT_ID
        obs_k = GraphKey.OBSERVATION_ID
        rec_k = GraphKey.RECORD_ID
        missing = tx.run(
            cast(
                LiteralString,
                "UNWIND $relationships AS relationship "
                f"OPTIONAL MATCH (source:{label} {{{snap_k}: $snapshot_id, "
                f"{obs_k}: relationship.source_observation_id}}) "
                f"OPTIONAL MATCH (target:{label} {{{snap_k}: $snapshot_id, "
                f"{obs_k}: relationship.target_observation_id}}) "
                "WITH relationship, source, target WHERE source IS NULL OR target IS NULL "
                f"RETURN relationship.properties.{rec_k} AS record_id, "
                "relationship.source_observation_id AS source_id, "
                "relationship.target_observation_id AS target_id, "
                "source IS NULL AS source_missing LIMIT 1",
            ),
            snapshot_id=snapshot_id,
            relationships=list(relationships),
        ).single()
        if missing is not None:
            role = "source" if missing["source_missing"] else "target"
            raise ValueError(
                f"Relationship {missing['record_id']} missing {role} observation "
                f"{missing[f'{role}_id']} in snapshot {snapshot_id}"
            )
        tx.run(
            cast(
                LiteralString,
                "UNWIND $relationships AS relationship "
                f"MATCH (source:{label} {{{snap_k}: $snapshot_id, "
                f"{obs_k}: relationship.source_observation_id}}), "
                f"(target:{label} {{{snap_k}: $snapshot_id, "
                f"{obs_k}: relationship.target_observation_id}}) "
                "CREATE (source)-[r:$(relationship.relationship_type)]->(target) "
                "SET r = relationship.properties",
            ),
            snapshot_id=snapshot_id,
            relationships=list(relationships),
        ).consume()

    @staticmethod
    def delete_snapshot_observations(tx: ManagedTransaction, snapshot_id: str) -> None:
        snap_k = GraphKey.SNAPSHOT_ID
        tx.run(
            cast(
                LiteralString,
                f"MATCH (:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}})-[r]->"
                f"(:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) "
                f"WHERE r.{snap_k} = $snapshot_id DELETE r",
            ),
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            cast(
                LiteralString,
                f"MATCH (n:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) DETACH DELETE n",
            ),
            snapshot_id=snapshot_id,
        ).consume()

    @staticmethod
    def delete_snapshot_context(tx: ManagedTransaction, snapshot_id: str) -> None:
        snap_k = GraphKey.SNAPSHOT_ID
        cs_lbl = GraphNodeType.COMPONENT_STATE.value
        cg_lbl = GraphNodeType.CODE_GRAPH.value
        f_lbl = GraphNodeType.FILE.value
        snap_lbl = GraphNodeType.SNAPSHOT.value
        ev_lbl = GraphNodeType.EVIDENCE.value
        scopes = RelationshipType.SCOPES.value
        has_ev = RelationshipType.HAS_EVIDENCE.value
        has_snap = RelationshipType.HAS_SNAPSHOT.value
        sel_snap = RelationshipType.SELECTS_SNAPSHOT.value
        evidences = RelationshipType.EVIDENCES.value

        tx.run(
            cast(
                LiteralString,
                f"MATCH (n) WHERE (n:{cs_lbl} OR n:{cg_lbl} OR n:{f_lbl}) "
                f"AND n.{snap_k} = $snapshot_id DETACH DELETE n",
            ),
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            cast(
                LiteralString,
                f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}})"
                f"-[r:{scopes}|{has_ev}]->() DELETE r",
            ),
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            cast(
                LiteralString,
                f"MATCH ()-[r:{has_snap}|{sel_snap} {{{snap_k}: $snapshot_id}}]->"
                f"(:{snap_lbl} {{{snap_k}: $snapshot_id}}) DELETE r",
            ),
            snapshot_id=snapshot_id,
        ).consume()
        tx.run(
            cast(
                LiteralString,
                f"MATCH (:{ev_lbl})-[r:{evidences} {{{snap_k}: $snapshot_id}}]->"
                f"(:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) DELETE r",
            ),
            snapshot_id=snapshot_id,
        ).consume()

    @staticmethod
    def cleanup_placeholder_run(
        tx: ManagedTransaction, snapshot_id: str, placeholder_run_id: str
    ) -> None:
        snap_k = GraphKey.SNAPSHOT_ID
        run_k = GraphKey.RUN_ID
        snap_lbl = GraphNodeType.SNAPSHOT.value
        run_lbl = GraphNodeType.EXTRACTION_RUN.value
        rec_by = RelationshipType.RECORDED_BY.value
        tx.run(
            cast(
                LiteralString,
                f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}})-[r:{rec_by}]->"
                f"(placeholder:{run_lbl} {{{run_k}: $placeholder_id}}) "
                "DELETE r "
                "WITH placeholder "
                f"WHERE NOT (placeholder)<-[:{rec_by}]-() "
                "DELETE placeholder",
            ),
            snapshot_id=snapshot_id,
            placeholder_id=placeholder_run_id,
        ).consume()

    @staticmethod
    def link_snapshot_observations(tx: ManagedTransaction, snapshot_id: str) -> None:
        snap_k = GraphKey.SNAPSHOT_ID
        snap_lbl = GraphNodeType.SNAPSHOT.value
        scopes = RelationshipType.SCOPES.value
        tx.run(
            cast(
                LiteralString,
                f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}}), "
                f"(o:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) "
                f"MERGE (s)-[:{scopes} {{{snap_k}: $snapshot_id}}]->(o)",
            ),
            snapshot_id=snapshot_id,
        ).consume()

    @staticmethod
    def link_code_graph_members(
        tx: ManagedTransaction, snapshot_id: str, rows: Sequence[Mapping[str, Any]]
    ) -> None:
        if not rows:
            return
        snap_k = GraphKey.SNAPSHOT_ID
        repo_k = GraphKey.REPO_ID
        obs_k = GraphKey.OBSERVATION_ID
        cg_lbl = GraphNodeType.CODE_GRAPH.value
        has_member = RelationshipType.HAS_MEMBER.value
        tx.run(
            cast(
                LiteralString,
                "UNWIND $rows AS row "
                f"MATCH (cg:{cg_lbl} {{{snap_k}: $snapshot_id, {repo_k}: row.{repo_k}}}) "
                "UNWIND row.member_observation_ids AS obs_id "
                f"MATCH (o:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id, {obs_k}: obs_id}}) "
                f"MERGE (cg)-[:{has_member} {{{snap_k}: $snapshot_id}}]->(o)",
            ),
            snapshot_id=snapshot_id,
            rows=list(rows),
        ).consume()

    @staticmethod
    def link_file_declarations(tx: ManagedTransaction, snapshot_id: str) -> None:
        snap_k = GraphKey.SNAPSHOT_ID
        repo_k = GraphKey.REPO_ID
        path_k = GraphKey.PATH
        kind_k = GraphKey.KIND
        src_file_k = GraphKey.SOURCE_FILE
        span_repo_k = f"{GraphKey.SPAN_PREFIX}{GraphKey.REPO_ID}"
        span_path_k = f"{GraphKey.SPAN_PREFIX}{GraphKey.PATH}"
        f_lbl = GraphNodeType.FILE.value
        declares = RelationshipType.DECLARES.value
        tx.run(
            cast(
                LiteralString,
                f"MATCH (f:{f_lbl} {{{snap_k}: $snapshot_id}}), "
                f"(o:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) "
                f"WHERE coalesce(o.{kind_k}, '') <> 'file' AND ("
                f"  (o.{span_repo_k} = f.{repo_k} AND o.{span_path_k} = f.{path_k}) "
                f"  OR (o.{repo_k} = f.{repo_k} AND o.{src_file_k} = f.{path_k})"
                ") "
                f"MERGE (f)-[:{declares} {{{snap_k}: $snapshot_id}}]->(o)",
            ),
            snapshot_id=snapshot_id,
        ).consume()

    @staticmethod
    def link_relationship_evidence(
        tx: ManagedTransaction, snapshot_id: str, links: Sequence[PropMap]
    ) -> None:
        if not links:
            return
        snap_k = GraphKey.SNAPSHOT_ID
        ev_k = GraphKey.EVIDENCE_ID
        rec_k = GraphKey.RECORD_ID
        ev_lbl = GraphNodeType.EVIDENCE.value
        evidences = RelationshipType.EVIDENCES.value
        tx.run(
            cast(
                LiteralString,
                "UNWIND $links AS link "
                f"MATCH (ev:{ev_lbl} {{{ev_k}: link.{ev_k}}}), "
                f"(src:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}})-"
                f"[r {{{rec_k}: link.{rec_k}, {snap_k}: $snapshot_id}}]->"
                f"(:{OBSERVATION_LABEL} {{{snap_k}: $snapshot_id}}) "
                f"MERGE (ev)-[e:{evidences} {{{snap_k}: $snapshot_id}}]->(src) "
                f"SET e.{ev_k} = link.{ev_k}",
            ),
            snapshot_id=snapshot_id,
            links=list(links),
        ).consume()

    def read_snapshot_context_hints(self, snapshot_id: str) -> Mapping[str, Any] | None:
        snap_k = GraphKey.SNAPSHOT_ID
        snap_lbl = GraphNodeType.SNAPSHOT.value
        proj_lbl = GraphNodeType.PROJECT.value
        stage_lbl = GraphNodeType.STAGE.value
        has_snap = RelationshipType.HAS_SNAPSHOT.value
        sel_snap = RelationshipType.SELECTS_SNAPSHOT.value
        return self.query_one(
            cast(
                LiteralString,
                f"OPTIONAL MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
                f"OPTIONAL MATCH (p:{proj_lbl})-[:{has_snap}]->(s) "
                f"OPTIONAL MATCH (st:{stage_lbl})-[:{sel_snap}]->(s) "
                "RETURN properties(s) AS snapshot, properties(p) AS project, "
                "properties(st) AS stage LIMIT 1",
            ),
            snapshot_id=snapshot_id,
        )

    def read_snapshot_context(self, snapshot_id: str) -> dict[str, Any]:
        snap_k = GraphKey.SNAPSHOT_ID
        repo_k = GraphKey.REPO_ID
        ev_k = GraphKey.EVIDENCE_ID
        path_k = GraphKey.PATH

        snap_lbl = GraphNodeType.SNAPSHOT.value
        proj_lbl = GraphNodeType.PROJECT.value
        stage_lbl = GraphNodeType.STAGE.value
        run_lbl = GraphNodeType.EXTRACTION_RUN.value
        cs_lbl = GraphNodeType.COMPONENT_STATE.value
        comp_lbl = GraphNodeType.COMPONENT.value
        cm_lbl = GraphNodeType.COMMIT.value
        cg_lbl = GraphNodeType.CODE_GRAPH.value
        f_lbl = GraphNodeType.FILE.value
        ev_lbl = GraphNodeType.EVIDENCE.value

        has_snap = RelationshipType.HAS_SNAPSHOT.value
        sel_snap = RelationshipType.SELECTS_SNAPSHOT.value
        rec_by = RelationshipType.RECORDED_BY.value
        has_comp = RelationshipType.HAS_COMPONENT.value
        of_comp = RelationshipType.OF_COMPONENT.value
        at_commit = RelationshipType.AT_COMMIT.value
        has_cg = RelationshipType.HAS_CODE_GRAPH.value
        has_file = RelationshipType.HAS_FILE.value
        has_ev = RelationshipType.HAS_EVIDENCE.value
        scopes = RelationshipType.SCOPES.value
        has_member = RelationshipType.HAS_MEMBER.value
        declares = RelationshipType.DECLARES.value
        evidences = RelationshipType.EVIDENCES.value

        base = (
            self.query_one(
                cast(
                    LiteralString,
                    f"OPTIONAL MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
                    f"OPTIONAL MATCH (p:{proj_lbl})-[:{has_snap}]->(s) "
                    f"OPTIONAL MATCH (st:{stage_lbl})-[:{sel_snap}]->(s) "
                    f"OPTIONAL MATCH (s)-[:{rec_by}]->(er:{run_lbl}) "
                    "RETURN properties(s) AS snapshot, properties(p) AS project, "
                    "collect(DISTINCT properties(st)) AS stages, "
                    "collect(DISTINCT properties(er)) AS extraction_runs",
                ),
                snapshot_id=snapshot_id,
            )
            or {}
        )
        comp_rows = self.query_all(
            cast(
                LiteralString,
                f"MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})-[:{has_comp}]->"
                f"(cs:{cs_lbl})-[:{of_comp}]->(c:{comp_lbl}) "
                f"OPTIONAL MATCH (cs)-[:{at_commit}]->(cm:{cm_lbl}) "
                f"OPTIONAL MATCH (cs)-[:{has_cg}]->(cg:{cg_lbl}) "
                f"OPTIONAL MATCH (cg)-[:{has_file}]->(f:{f_lbl}) "
                "RETURN properties(c) AS component, properties(cs) AS component_state, "
                "properties(cm) AS commit, properties(cg) AS code_graph, "
                "collect(DISTINCT properties(f)) AS files "
                f"ORDER BY component.{repo_k}",
            ),
            snapshot_id=snapshot_id,
        )
        ev_rows = self.query_all(
            cast(
                LiteralString,
                f"MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})-[:{has_ev}]->(ev:{ev_lbl}) "
                f"RETURN properties(ev) AS evidence ORDER BY ev.{ev_k}",
            ),
            snapshot_id=snapshot_id,
        )
        counts = self.query_one(
            cast(
                LiteralString,
                f"OPTIONAL MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})"
                f"-[sc:{scopes}]->(:{OBSERVATION_LABEL}) "
                "WITH count(DISTINCT sc) AS scoped "
                f"OPTIONAL MATCH (:{cg_lbl} {{{snap_k}: $snapshot_id}})"
                f"-[hm:{has_member}]->(:{OBSERVATION_LABEL}) "
                "WITH scoped, count(DISTINCT hm) AS members "
                f"OPTIONAL MATCH (:{f_lbl} {{{snap_k}: $snapshot_id}})"
                f"-[dc:{declares}]->(:{OBSERVATION_LABEL}) "
                "WITH scoped, members, count(DISTINCT dc) AS declared "
                f"OPTIONAL MATCH (:{ev_lbl})-[evr:{evidences} {{{snap_k}: $snapshot_id}}]->"
                f"(:{OBSERVATION_LABEL}) "
                "RETURN scoped, members, declared, count(DISTINCT evr) AS evidence_links",
            ),
            snapshot_id=snapshot_id,
        )
        return {
            "snapshot": base.get("snapshot"),
            "project": base.get("project"),
            "stages": [item for item in base.get("stages", ()) if item],
            "extraction_runs": [item for item in base.get("extraction_runs", ()) if item],
            "components": [
                {
                    "component": row["component"],
                    "component_state": row["component_state"],
                    "commit": row["commit"],
                    "code_graph": row["code_graph"],
                    "files": sorted(
                        (f for f in row["files"] if f),
                        key=lambda item: item[path_k],
                    ),
                }
                for row in comp_rows
            ],
            "evidences": [row["evidence"] for row in ev_rows],
            "counts": dict(counts) if counts else {},
        }


def _prop_map_mapped(
    prefix: str,
    keys: Sequence[str],
    *,
    fixed: PropMap,
    field_map: StrMap,
) -> tuple[str, dict[str, Any]]:
    fixed_values: dict[str, Any] = {str(k): v for k, v in fixed.items()}
    mapped_fields: dict[str, str] = {str(k): str(v) for k, v in field_map.items()}
    parts: list[str] = []
    params: dict[str, Any] = {}
    for key in keys:
        _ident(key, "property")
        if key in fixed_values:
            param_name = f"{prefix}_{key}"
            parts.append(f"{key}: ${param_name}")
            params[param_name] = fixed_values[key]
        else:
            row_field = _ident(mapped_fields.get(key, key), "row field")
            parts.append(f"{key}: row.{row_field}")
    return "{ " + ", ".join(parts) + " }" if parts else "", params
