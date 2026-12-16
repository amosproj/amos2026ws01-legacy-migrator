"""Lightweight, zero-dependency Neo4j OGM/store primitives over the official driver."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, LiteralString, cast

from neo4j import Driver, ManagedTransaction

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

type PropMap = Mapping[Any, Any]
type StrMap = Mapping[Any, str]


def _ident(value: str, kind: str = "identifier") -> str:
    if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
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
    field_map: StrMap | None = None,
) -> tuple[str, dict[str, Any]]:
    """Render a Cypher property map `{k: ...}` and collect any bound parameter values."""
    fixed_values: dict[str, Any] = {str(k): v for k, v in (fixed or {}).items()}
    mapped_fields: dict[str, str] = {str(k): str(v) for k, v in (field_map or {}).items()}
    parts: list[str] = []
    params: dict[str, Any] = {}
    for raw_key in keys:
        key = _ident(str(raw_key), "property")
        if key in fixed_values:
            param_name = f"{prefix}_{key}"
            parts.append(f"{key}: ${param_name}")
            params[param_name] = fixed_values[key]
        elif row_var is not None:
            row_field = _ident(mapped_fields.get(key, key), "row field")
            parts.append(f"{key}: {row_var}.{row_field}")
        else:
            raise ValueError(f"Missing value source for key {key!r}")
    return "{ " + ", ".join(parts) + " }" if parts else "", params


def _value_map(prefix: str, values: PropMap | None) -> tuple[str, dict[str, Any]]:
    if not values:
        return "", {}
    parts: list[str] = []
    params: dict[str, Any] = {}
    for raw_key, value in values.items():
        key = _ident(str(raw_key), "property")
        param_name = f"{prefix}_{key}"
        parts.append(f"{key}: ${param_name}")
        params[param_name] = value
    return "{ " + ", ".join(parts) + " }", params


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

    def ensure_relationship_constraints(
        self,
        relationship_types: Iterable[str],
        *,
        property_key: str = "record_id",
    ) -> None:
        prop = _ident(property_key, "property")
        for relationship_type in sorted(set(relationship_types)):
            escaped_type = _escape_rel_type(relationship_type)
            query = cast(
                LiteralString,
                "CREATE CONSTRAINT $name IF NOT EXISTS "
                f"FOR ()-[r:`{escaped_type}`]-() REQUIRE r.{prop} IS UNIQUE",
            )
            self.driver.execute_query(
                query,
                name=f"relationship_{prop}_{sha256(relationship_type.encode()).hexdigest()}",
                database_=self.database,
            )

    def execute_write[T](self, work: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        with self.driver.session(database=self.database) as session:
            return session.execute_write(work, *args, **kwargs)

    def query_all(self, query: LiteralString, **params: Any) -> list[Any]:
        records, _, _ = self.driver.execute_query(
            query, database_=self.database, routing_="r", **params
        )
        return list(records)

    def query_one(self, query: LiteralString, **params: Any) -> Any | None:
        records = self.query_all(query, **params)
        return records[0] if records else None

    def find_nodes(
        self,
        model: NodeModel,
        *,
        where: PropMap | None = None,
        order_by: str | None = None,
    ) -> list[dict[str, Any]]:
        label = _ident(model.label, "node label")
        match_clause, params = _value_map("w", where)
        node_pattern = f"(n:{label} {match_clause})" if match_clause else f"(n:{label})"
        order_clause = f" ORDER BY n.{_ident(order_by, 'property')}" if order_by else ""
        query = cast(
            LiteralString,
            f"MATCH {node_pattern} RETURN properties(n) AS properties{order_clause}",
        )
        return [dict(row["properties"]) for row in self.query_all(query, **params)]

    @staticmethod
    def merge_node(
        tx: ManagedTransaction,
        model: NodeModel,
        *,
        key_values: PropMap,
        props: PropMap,
        replace_props: bool = False,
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
        replace_props: bool = False,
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
        replace_props: bool = False,
    ) -> None:
        rel_type = _ident(edge.rel_type, "relationship type")
        src_label = _ident(edge.source.label, "node label")
        dst_label = _ident(edge.target.label, "node label")
        src_map, src_params = _prop_map("s", edge.source.key_fields, fixed=source_values)
        dst_map, dst_params = _prop_map("t", edge.target.key_fields, fixed=target_values)
        edge_map, edge_params = _prop_map("e", edge.edge_keys, fixed=edge_values)
        rel_pattern = f"[r:{rel_type} {edge_map}]" if edge_map else f"[r:{rel_type}]"
        op = "=" if replace_props else "+="
        set_clause = f" SET r {op} $props" if props else ""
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
        edge_field_map: StrMap | None = None,
        props_field: str | None = None,
        props_from_row: StrMap | None = None,
        replace_props: bool = False,
    ) -> None:
        if not rows:
            return
        rel_type = _ident(edge.rel_type, "relationship type")
        src_label = _ident(edge.source.label, "node label")
        dst_label = _ident(edge.target.label, "node label")

        src_map, src_params = _prop_map(
            "fs",
            edge.source.key_fields,
            fixed=fixed_source,
            row_var="row",
            field_map=source_field_map,
        )
        dst_map, dst_params = _prop_map(
            "ft",
            edge.target.key_fields,
            fixed=fixed_target,
            row_var="row",
            field_map=target_field_map,
        )
        edge_map, edge_params = _prop_map(
            "fe",
            edge.edge_keys,
            fixed=fixed_edge,
            row_var="row",
            field_map=edge_field_map,
        )
        rel_pattern = f"[r:{rel_type} {edge_map}]" if edge_map else f"[r:{rel_type}]"

        set_parts: list[str] = []
        if props_field is not None:
            op = "=" if replace_props else "+="
            set_parts.append(f"r {op} row.{_ident(props_field, 'row field')}")
        for prop, row_field in (props_from_row or {}).items():
            set_parts.append(
                f"r.{_ident(str(prop), 'property')} = row.{_ident(str(row_field), 'row field')}"
            )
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
    def delete_nodes(tx: ManagedTransaction, model: NodeModel, *, where: PropMap) -> None:
        if not where:
            raise ValueError("delete_nodes requires at least one filter property in 'where'")
        label = _ident(model.label, "node label")
        match_clause, params = _value_map("w", where)
        query = cast(LiteralString, f"MATCH (n:{label} {match_clause}) DETACH DELETE n")
        tx.run(query, **params).consume()
