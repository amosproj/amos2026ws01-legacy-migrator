"""Tree-sitter Java parsing primitives and shared AST value objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from typing import Literal

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from migration_assistant.domain.database import JpaEntityMeta, NamedQueryDef, make_span
from shared_contracts.source_span import SourceSpan

type RawJavaOpKind = Literal[
    "jpa_find",
    "jpa_persist",
    "jpa_merge",
    "jpa_remove",
    "jpa_refresh",
    "jpa_dirty_write",
    "jpa_named_query",
    "jpa_query",
    "jpa_native_query",
    "jpa_criteria_read",
    "jpa_criteria_write",
    "panache_read",
    "panache_write",
    "jdbc_query",
    "jdbc_update",
    "unknown_operation",
]


@cache
def java_tree_sitter_parser() -> Parser:
    """Return a cached Tree-sitter Java parser."""
    language = Language(tree_sitter_java.language())
    return Parser(language)


def node_text(node: Node | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", errors="replace")


def node_span(node: Node, repo_id: str, commit_sha: str, path: str) -> SourceSpan:
    start_line = node.start_point.row + 1
    end_line = max(start_line, node.end_point.row + (1 if node.end_point.column > 0 else 0))
    return make_span(repo_id, commit_sha, path, start_line, end_line)


def simple_type_name(raw_type: str) -> str:
    base = raw_type.strip()
    if "<" in base:
        base = base.split("<", 1)[0].strip()
    if "[" in base:
        base = base.split("[", 1)[0].strip()
    if "." in base:
        base = base.rsplit(".", 1)[-1].strip()
    return base


def generic_first_arg_type(raw_type: str) -> str | None:
    if "<" not in raw_type or ">" not in raw_type:
        return None
    inside = raw_type.split("<", 1)[1].rsplit(">", 1)[0].strip()
    if not inside or "?" in inside:
        return None
    first = inside.split(",", 1)[0].strip()
    return simple_type_name(first) if first else None


def _unquote_java_string(raw: str) -> str | None:
    text = raw.strip()
    if text.startswith('"""') and text.endswith('"""') and len(text) >= 6:
        body = text[3:-3]
        if body.startswith("\n"):
            body = body[1:]
        elif body.startswith("\r\n"):
            body = body[2:]
        return body
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        inner = text[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )
    return None


@dataclass
class AnnotationInfo:
    name: str
    values: dict[str, Node]
    node: Node


@dataclass(frozen=True)
class RawJavaDbOperation:
    repo_id: str
    path: str
    enclosing_class: str
    enclosing_class_span: SourceSpan
    enclosing_method: str | None
    enclosing_method_span: SourceSpan | None
    persistence_unit_hint: str | None
    kind: RawJavaOpKind
    target_entity: str | None
    query_name: str | None
    query_text: str | None
    span: SourceSpan


@dataclass
class ClassAstContext:
    repo_id: str
    commit_sha: str
    path: str
    package_name: str
    class_name: str
    qualified_name: str
    superclass_name: str | None
    superclass_raw: str | None
    interfaces_raw: list[str]
    node: Node
    span: SourceSpan
    annotations: list[AnnotationInfo]
    is_transactional_class: bool
    panache_target_entity: str | None = None
    field_types: dict[str, str] = field(default_factory=dict)
    em_fields: dict[str, str | None] = field(default_factory=dict)
    jdbc_fields: set[str] = field(default_factory=set)
    method_return_types: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedJavaComponent:
    entities: dict[str, JpaEntityMeta] = field(default_factory=dict)
    embeddables: set[str] = field(default_factory=set)
    named_queries: dict[str, NamedQueryDef] = field(default_factory=dict)
    operations: list[RawJavaDbOperation] = field(default_factory=list)
    classes: dict[str, ClassAstContext] = field(default_factory=dict)


def extract_annotations(modifiers_owner: Node) -> list[AnnotationInfo]:
    annotations: list[AnnotationInfo] = []
    for child in modifiers_owner.named_children:
        if child.type == "modifiers":
            for mod in child.named_children:
                if mod.type in ("marker_annotation", "annotation"):
                    ann = _parse_annotation(mod)
                    if ann is not None:
                        annotations.append(ann)
        elif child.type in ("marker_annotation", "annotation"):
            ann = _parse_annotation(child)
            if ann is not None:
                annotations.append(ann)
    return annotations


def _parse_annotation(node: Node) -> AnnotationInfo | None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    simple_name = node_text(name_node).rsplit(".", 1)[-1]
    values: dict[str, Node] = {}
    args = node.child_by_field_name("arguments")
    if args is not None:
        for arg in args.named_children:
            if arg.type == "element_value_pair":
                k_node = arg.child_by_field_name("key")
                v_node = arg.child_by_field_name("value")
                if k_node is not None and v_node is not None:
                    values[node_text(k_node)] = v_node
            else:
                values["value"] = arg
    return AnnotationInfo(name=simple_name, values=values, node=node)


def eval_string_expr(
    node: Node | None,
    constants: dict[str, str],
    current_class: str | None = None,
    local_strings: dict[str, str] | None = None,
) -> str | None:
    if node is None:
        return None
    ntype = node.type
    if ntype in ("string_literal", "multiline_string_literal"):
        return _unquote_java_string(node_text(node))
    if ntype == "parenthesized_expression":
        inner = node.named_child(0) if node.named_child_count else None
        return eval_string_expr(inner, constants, current_class, local_strings)
    if ntype == "binary_expression":
        raw = node_text(node)
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is not None and right is not None and "+" in raw:
            l_val = eval_string_expr(left, constants, current_class, local_strings)
            r_val = eval_string_expr(right, constants, current_class, local_strings)
            if l_val is not None and r_val is not None:
                return l_val + r_val
        return None
    if ntype == "identifier":
        ident = node_text(node)
        if local_strings and ident in local_strings:
            return local_strings[ident]
        if current_class and f"{current_class}.{ident}" in constants:
            return constants[f"{current_class}.{ident}"]
        return constants.get(ident)
    if ntype == "field_access":
        obj = node_text(node.child_by_field_name("object"))
        fld = node_text(node.child_by_field_name("field"))
        if obj == "this" and current_class:
            return constants.get(f"{current_class}.{fld}")
        simple_obj = obj.rsplit(".", 1)[-1]
        return constants.get(f"{simple_obj}.{fld}")
    return None


def extract_class_literal(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "class_literal":
        type_child = node.named_child(0) if node.named_child_count else None
        if type_child is not None:
            return simple_type_name(node_text(type_child))
    text = node_text(node).strip()
    if text.endswith(".class"):
        return simple_type_name(text.removesuffix(".class"))
    return None


def _walk_named_declarations(root: Node, package_name: str) -> list[tuple[Node, str, str]]:
    found: list[tuple[Node, str, str]] = []

    def _visit(node: Node, prefix: str) -> None:
        for child in node.named_children:
            if child.type == "class_declaration":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    cname = node_text(name_node)
                    qname = f"{prefix}.{cname}" if prefix else cname
                    found.append((child, cname, qname))
                    body = child.child_by_field_name("body")
                    if body is not None:
                        _visit(body, qname)
            elif child.type in ("class_body", "program"):
                _visit(child, prefix)

    _visit(root, package_name)
    return found


def _extract_interfaces(cls_node: Node) -> list[str]:
    ifaces_node = cls_node.child_by_field_name("interfaces")
    if ifaces_node is None:
        return []
    out: list[str] = []
    for child in ifaces_node.named_children:
        if child.type == "type_list":
            out.extend(node_text(t).strip() for t in child.named_children if node_text(t).strip())
        else:
            txt = node_text(child).removeprefix("implements").strip()
            if txt:
                out.append(txt)
    return out


def _getter_property_name(method_name: str) -> str | None:
    if method_name.startswith("get") and len(method_name) > 3:
        first = method_name[3]
        return first.lower() + method_name[4:]
    return None


def _iter_ast(node: Node) -> list[Node]:
    nodes: list[Node] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        nodes.append(cur)
        stack.extend(reversed(cur.named_children))
    return nodes
