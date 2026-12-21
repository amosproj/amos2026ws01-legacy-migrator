"""Shared Tree-sitter Java AST & JPA XML metadata indexer for Java database adapters (#183).

Cached once per component inside ``shared_cache['java_component_index']`` so
``JpaAccessAdapter``, ``QuarkusPanacheAccessAdapter``, and future Java adapters
(such as ``QuarkusJakartaNoSqlAdapter`` or ``SpringDataAdapter``) share parsed
ASTs, string constants, class hierarchies, and entity metadata without re-parsing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from pathlib import PurePosixPath
from typing import Any, Literal

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from migration_assistant.adapters.outbound.database.syntax_parsers import ExpatXmlConfigParser
from migration_assistant.application.ports.database_extraction import XmlConfigParser
from migration_assistant.domain.database import (
    DatabaseRulesCatalog,
    EntityFieldRelation,
    JpaEntityMeta,
    NamedQueryDef,
    NormalizedSourceFile,
    XmlElement,
    load_database_rules,
    make_span,
)
from shared_contracts.records import TableNamingSource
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


def resolve_entity_table_metadata(
    entity: JpaEntityMeta,
    entities: dict[str, JpaEntityMeta],
) -> tuple[str, str | None, TableNamingSource]:
    """Resolve physical table name, schema, and naming source including SINGLE_TABLE inheritance."""
    if entity.explicit_table:
        return entity.explicit_table, entity.schema_name, "explicit"
    cur_parent_name = entity.superclass_name
    visited: set[str] = {entity.class_name}
    while cur_parent_name and cur_parent_name not in visited:
        visited.add(cur_parent_name)
        parent = entities.get(cur_parent_name)
        if parent is None:
            break
        if parent.inheritance_strategy in {"JOINED", "TABLE_PER_CLASS"}:
            break
        if parent.explicit_table:
            return parent.explicit_table, parent.schema_name or entity.schema_name, "explicit"
        cur_parent_name = parent.superclass_name
    return entity.entity_name, entity.schema_name, "jpa_default"


def parse_java_database_facts(
    java_files: list[tuple[str, str, str, str]],
    *,
    rules: DatabaseRulesCatalog | None = None,
) -> ParsedJavaComponent:
    """Two-pass Tree-sitter extraction over (repo_id, commit_sha, path, content) Java files."""
    catalog = rules or load_database_rules()
    ann_rules = catalog.jpa.annotations
    em_rules = catalog.jpa.entity_manager_methods
    panache_bases = set(catalog.quarkus.panache.base_types)
    panache_reads = set(catalog.quarkus.panache.read_methods)
    panache_writes = set(catalog.quarkus.panache.write_methods)
    jdbc_receivers = set(catalog.jdbc_api.receiver_type_hints)
    jdbc_methods = set(catalog.jdbc_api.statement_methods)
    join_ann_names = {ann_rules.join_table, ann_rules.collection_table}

    parser = java_tree_sitter_parser()
    result = ParsedJavaComponent()
    constants: dict[str, str] = {}
    parsed_classes: list[ClassAstContext] = []

    file_trees: list[tuple[str, str, str, Node, str]] = []
    for repo_id, commit_sha, path, content in java_files:
        tree = parser.parse(content.encode("utf-8"))
        pkg = ""
        for child in tree.root_node.named_children:
            if child.type == "package_declaration":
                for sub in child.named_children:
                    if sub.type in ("scoped_identifier", "identifier"):
                        pkg = node_text(sub)
                        break
        file_trees.append((repo_id, commit_sha, path, tree.root_node, pkg))
        for cls_node, cname, _qname in _walk_named_declarations(tree.root_node, pkg):
            body = cls_node.child_by_field_name("body")
            if body is None:
                continue
            for member in body.named_children:
                if member.type != "field_declaration":
                    continue
                type_node = member.child_by_field_name("type")
                if simple_type_name(node_text(type_node)) != "String":
                    continue
                for decl in member.named_children:
                    if decl.type == "variable_declarator":
                        v_name = node_text(decl.child_by_field_name("name"))
                        v_val = eval_string_expr(
                            decl.child_by_field_name("value"), constants, cname
                        )
                        if v_name and v_val is not None:
                            constants[f"{cname}.{v_name}"] = v_val
                            constants.setdefault(v_name, v_val)

    for repo_id, commit_sha, path, root_node, pkg in file_trees:
        for cls_node, cname, qname in _walk_named_declarations(root_node, pkg):
            cls_span = node_span(cls_node, repo_id, commit_sha, path)
            anns = extract_annotations(cls_node)
            ann_by_name = {a.name: a for a in anns}

            superclass_raw: str | None = None
            superclass_name: str | None = None
            sc_node = cls_node.child_by_field_name("superclass")
            if sc_node is not None:
                superclass_raw = node_text(sc_node).removeprefix("extends").strip() or None
                if superclass_raw:
                    superclass_name = simple_type_name(superclass_raw) or None

            interfaces_raw = _extract_interfaces(cls_node)
            is_transactional_class = bool(
                {"Transactional", "Stateless", "Singleton"} & set(ann_by_name)
            )
            cls_ctx = ClassAstContext(
                repo_id=repo_id,
                commit_sha=commit_sha,
                path=path,
                package_name=pkg,
                class_name=cname,
                qualified_name=qname,
                superclass_name=superclass_name,
                superclass_raw=superclass_raw,
                interfaces_raw=interfaces_raw,
                node=cls_node,
                span=cls_span,
                annotations=anns,
                is_transactional_class=is_transactional_class,
            )

            # Detect PanacheRepository<Entity> / PanacheRepositoryBase<Entity, Id> implementations
            for raw_supert in ([superclass_raw] if superclass_raw else []) + interfaces_raw:
                if simple_type_name(raw_supert) in {"PanacheRepository", "PanacheRepositoryBase"}:
                    repo_target = generic_first_arg_type(raw_supert)
                    if repo_target:
                        cls_ctx.panache_target_entity = repo_target

            for ann in anns:
                _collect_named_queries(
                    ann,
                    cname,
                    constants,
                    repo_id,
                    commit_sha,
                    path,
                    result.named_queries,
                    ann_rules.named_query,
                    ann_rules.named_native_query,
                    ann_rules.named_queries,
                    ann_rules.named_native_queries,
                )

            if ann_rules.embeddable in ann_by_name:
                result.embeddables.add(cname)

            entity_meta: JpaEntityMeta | None = None
            if ann_rules.entity in ann_by_name:
                ent_ann = ann_by_name[ann_rules.entity]
                ent_name = eval_string_expr(ent_ann.values.get("name"), constants, cname) or cname
                explicit_table: str | None = None
                schema_name: str | None = None
                if ann_rules.table in ann_by_name:
                    tbl_ann = ann_by_name[ann_rules.table]
                    explicit_table = eval_string_expr(tbl_ann.values.get("name"), constants, cname)
                    schema_name = eval_string_expr(tbl_ann.values.get("schema"), constants, cname)
                inh_strategy: str | None = None
                if ann_rules.inheritance in ann_by_name:
                    strat_node = ann_by_name[ann_rules.inheritance].values.get("strategy")
                    if strat_node is not None:
                        inh_strategy = node_text(strat_node).rsplit(".", 1)[-1]
                entity_meta = JpaEntityMeta(
                    class_name=cname,
                    qualified_name=qname,
                    entity_name=ent_name,
                    explicit_table=explicit_table,
                    schema_name=schema_name,
                    superclass_name=superclass_name,
                    inheritance_strategy=inh_strategy,
                    is_panache=superclass_name in panache_bases,
                    span=cls_span,
                )
                for ann in anns:
                    if ann.name == ann_rules.secondary_table:
                        st_name = eval_string_expr(ann.values.get("name"), constants, cname)
                        if st_name:
                            entity_meta.secondary_tables.append(
                                (st_name, node_span(ann.node, repo_id, commit_sha, path))
                            )

            body = cls_node.child_by_field_name("body")
            if body is not None:
                for member in body.named_children:
                    if member.type == "field_declaration":
                        raw_type = node_text(member.child_by_field_name("type"))
                        simple_t = simple_type_name(raw_type)
                        elem_t = generic_first_arg_type(raw_type)
                        f_anns = extract_annotations(member)
                        pu_hint = _pu_from_annotations(
                            f_anns, constants, cname, set(ann_rules.persistence_context)
                        )
                        join_tbl = _join_table_from_annotations(
                            f_anns, constants, cname, repo_id, commit_sha, path, join_ann_names
                        )
                        for decl in member.named_children:
                            if decl.type != "variable_declarator":
                                continue
                            fname = node_text(decl.child_by_field_name("name"))
                            if not fname:
                                continue
                            cls_ctx.field_types[fname] = raw_type
                            if simple_t == "EntityManager":
                                cls_ctx.em_fields[fname] = pu_hint
                            elif simple_t in jdbc_receivers:
                                cls_ctx.jdbc_fields.add(fname)
                            if entity_meta is not None:
                                if join_tbl is not None:
                                    entity_meta.join_tables.append(join_tbl)
                                entity_meta.field_relations[fname] = EntityFieldRelation(
                                    field_name=fname,
                                    target_type=elem_t or simple_t,
                                    join_table=join_tbl[0] if join_tbl else None,
                                    join_table_span=join_tbl[1] if join_tbl else None,
                                )
                    elif member.type == "method_declaration":
                        m_name = node_text(member.child_by_field_name("name"))
                        ret_type = node_text(member.child_by_field_name("type"))
                        if m_name and ret_type:
                            cls_ctx.method_return_types[m_name] = ret_type
                        if entity_meta is not None:
                            m_anns = extract_annotations(member)
                            join_tbl = _join_table_from_annotations(
                                m_anns, constants, cname, repo_id, commit_sha, path, join_ann_names
                            )
                            if join_tbl is not None:
                                entity_meta.join_tables.append(join_tbl)
                                prop_name = _getter_property_name(m_name)
                                if prop_name:
                                    elem_t = generic_first_arg_type(ret_type) or simple_type_name(
                                        ret_type
                                    )
                                    entity_meta.field_relations[prop_name] = EntityFieldRelation(
                                        field_name=prop_name,
                                        target_type=elem_t,
                                        join_table=join_tbl[0],
                                        join_table_span=join_tbl[1],
                                    )

            if entity_meta is not None:
                result.entities[cname] = entity_meta
                if entity_meta.entity_name != cname:
                    result.entities.setdefault(entity_meta.entity_name, entity_meta)
                if entity_meta.is_panache:
                    cls_ctx.panache_target_entity = cname

            result.classes[cname] = cls_ctx
            parsed_classes.append(cls_ctx)

    for ent in list(result.entities.values()):
        cur = ent.superclass_name
        visited: set[str] = set()
        while cur and cur not in visited:
            visited.add(cur)
            if cur in panache_bases:
                ent.is_panache = True
                if ent.class_name in result.classes:
                    result.classes[ent.class_name].panache_target_entity = ent.class_name
                break
            parent = result.entities.get(cur)
            cur = parent.superclass_name if parent else None

    for cls_ctx in parsed_classes:
        body = cls_ctx.node.child_by_field_name("body")
        if body is None:
            continue
        for member in body.named_children:
            if member.type not in ("method_declaration", "constructor_declaration"):
                continue
            _analyze_callable(
                cls_ctx,
                member,
                constants,
                result,
                em_rules=em_rules,
                panache_reads=panache_reads,
                panache_writes=panache_writes,
                jdbc_receivers=jdbc_receivers,
                jdbc_methods=jdbc_methods,
            )

    return result


def apply_orm_xml_mappings(
    orm_files: list[NormalizedSourceFile],
    parsed_java: ParsedJavaComponent,
    *,
    xml_parser: XmlConfigParser | None = None,
    rules: DatabaseRulesCatalog | None = None,
) -> None:
    """Apply JPA ``orm.xml`` and ``<mapping-file>`` entity/table/query overrides."""
    parser = xml_parser or ExpatXmlConfigParser()
    tags = (rules or load_database_rules()).jpa.xml_tags

    for src in orm_files:
        root = parser.parse(src.content)
        if root is None or root.tag != "entity-mappings":
            continue
        pkg = root.child_text("package") or ""

        def _collect_xml_queries(
            parent: XmlElement, owner_cls: str | None, source: NormalizedSourceFile = src
        ) -> None:
            for nq in parent.children_named(tags.named_query):
                qname = nq.attrib.get("name", "").strip()
                qtext = nq.child_text("query")
                if qname and qtext:
                    parsed_java.named_queries[qname] = NamedQueryDef(
                        name=qname,
                        query=qtext,
                        is_native=False,
                        result_class=None,
                        owner_class=owner_cls,
                        span=make_span(
                            source.repo_id,
                            source.commit_sha,
                            source.path,
                            nq.start_line,
                            nq.end_line,
                        ),
                    )
            for nnq in parent.children_named(tags.named_native_query):
                qname = nnq.attrib.get("name", "").strip()
                qtext = nnq.child_text("query")
                rcls = nnq.attrib.get("result-class", "").rsplit(".", 1)[-1] or None
                if qname and qtext:
                    parsed_java.named_queries[qname] = NamedQueryDef(
                        name=qname,
                        query=qtext,
                        is_native=True,
                        result_class=rcls,
                        owner_class=owner_cls,
                        span=make_span(
                            source.repo_id,
                            source.commit_sha,
                            source.path,
                            nnq.start_line,
                            nnq.end_line,
                        ),
                    )

        _collect_xml_queries(root, None)

        for ent_el in root.children_named(tags.entity):
            raw_cls = ent_el.attrib.get("class", "").strip()
            if not raw_cls:
                continue
            qname = f"{pkg}.{raw_cls}" if (pkg and "." not in raw_cls) else raw_cls
            cname = qname.rsplit(".", 1)[-1]
            ent_name = ent_el.attrib.get("name", "").strip() or cname
            ent_span = make_span(
                src.repo_id, src.commit_sha, src.path, ent_el.start_line, ent_el.end_line
            )
            tbl_els = ent_el.children_named(tags.table)
            tbl_name = tbl_els[0].attrib.get("name", "").strip() or None if tbl_els else None
            tbl_schema = tbl_els[0].attrib.get("schema", "").strip() or None if tbl_els else None

            existing = parsed_java.entities.get(cname)
            if existing is not None:
                if tbl_name:
                    existing.explicit_table = tbl_name
                if tbl_schema:
                    existing.schema_name = tbl_schema
            else:
                existing = JpaEntityMeta(
                    class_name=cname,
                    qualified_name=qname,
                    entity_name=ent_name,
                    explicit_table=tbl_name,
                    schema_name=tbl_schema,
                    superclass_name=None,
                    inheritance_strategy=None,
                    is_panache=False,
                    span=ent_span,
                )
                parsed_java.entities[cname] = existing
                if ent_name != cname:
                    parsed_java.entities.setdefault(ent_name, existing)

            _collect_xml_queries(ent_el, cname)
            join_els = [el for jtag in tags.join_tables for el in ent_el.find_all(jtag)]
            for jt_el in join_els:
                jt_name = jt_el.attrib.get("name", "").strip()
                if jt_name:
                    existing.join_tables.append(
                        (
                            jt_name,
                            make_span(
                                src.repo_id,
                                src.commit_sha,
                                src.path,
                                jt_el.start_line,
                                jt_el.end_line,
                            ),
                        )
                    )


def get_or_parse_component_java(
    files: list[NormalizedSourceFile],
    shared_cache: dict[str, Any],
    *,
    rules: DatabaseRulesCatalog,
    xml_parser: XmlConfigParser | None = None,
) -> ParsedJavaComponent:
    """Parse (or reuse cached) Java AST + JPA orm.xml mappings for one component."""
    cached = shared_cache.get("java_component_index")
    if isinstance(cached, ParsedJavaComponent):
        return cached

    java_inputs = [
        (src.repo_id, src.commit_sha, src.path, src.content)
        for src in files
        if src.language == "java" or src.path.endswith(".java")
    ]
    parsed = (
        parse_java_database_facts(java_inputs, rules=rules)
        if java_inputs
        else ParsedJavaComponent()
    )

    orm_xml_files = [
        src for src in files if src.name.endswith("orm.xml") or src.path.endswith(".orm.xml")
    ]
    referenced_names = {
        PurePosixPath(str(mf)).name for mf in (shared_cache.get("jpa_mapping_files") or ())
    }
    if referenced_names:
        seen_paths = {s.path for s in orm_xml_files}
        for src in files:
            if (
                src.name in referenced_names
                and src.path not in seen_paths
                and src.name not in rules.jpa.persistence_xml_names
            ):
                orm_xml_files.append(src)

    if orm_xml_files:
        apply_orm_xml_mappings(orm_xml_files, parsed, xml_parser=xml_parser, rules=rules)

    shared_cache["java_component_index"] = parsed
    return parsed


def _pu_from_annotations(
    anns: list[AnnotationInfo],
    constants: dict[str, str],
    cname: str,
    pu_ann_names: set[str],
) -> str | None:
    for ann in anns:
        if ann.name in pu_ann_names:
            return eval_string_expr(ann.values.get("unitName"), constants, cname)
    return None


def _join_table_from_annotations(
    anns: list[AnnotationInfo],
    constants: dict[str, str],
    cname: str,
    repo_id: str,
    commit_sha: str,
    path: str,
    join_ann_names: set[str],
) -> tuple[str, SourceSpan] | None:
    for ann in anns:
        if ann.name in join_ann_names:
            jt_name = eval_string_expr(ann.values.get("name"), constants, cname)
            if jt_name:
                return jt_name, node_span(ann.node, repo_id, commit_sha, path)
    return None


def _collect_named_queries(
    ann: AnnotationInfo,
    owner_class: str,
    constants: dict[str, str],
    repo_id: str,
    commit_sha: str,
    path: str,
    dest: dict[str, NamedQueryDef],
    nq_name: str,
    nnq_name: str,
    nqs_name: str,
    nnqs_name: str,
) -> None:
    if ann.name in (nq_name, nnq_name):
        q_name = eval_string_expr(ann.values.get("name"), constants, owner_class)
        q_text = eval_string_expr(ann.values.get("query"), constants, owner_class)
        res_cls = extract_class_literal(ann.values.get("resultClass"))
        if q_name and q_text is not None:
            dest[q_name] = NamedQueryDef(
                name=q_name,
                query=q_text,
                is_native=ann.name == nnq_name,
                result_class=res_cls,
                owner_class=owner_class,
                span=node_span(ann.node, repo_id, commit_sha, path),
            )
    elif ann.name in (nqs_name, nnqs_name):
        val_node = ann.values.get("value")
        if val_node is not None:
            for child in val_node.named_children:
                if child.type in ("annotation", "marker_annotation"):
                    nested = _parse_annotation(child)
                    if nested is not None:
                        _collect_named_queries(
                            nested,
                            owner_class,
                            constants,
                            repo_id,
                            commit_sha,
                            path,
                            dest,
                            nq_name,
                            nnq_name,
                            nqs_name,
                            nnqs_name,
                        )


def _iter_ast(node: Node) -> list[Node]:
    nodes: list[Node] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        nodes.append(cur)
        stack.extend(reversed(cur.named_children))
    return nodes


def _analyze_callable(
    cls_ctx: ClassAstContext,
    callable_node: Node,
    constants: dict[str, str],
    parsed: ParsedJavaComponent,
    *,
    em_rules: Any,
    panache_reads: set[str],
    panache_writes: set[str],
    jdbc_receivers: set[str],
    jdbc_methods: set[str],
) -> None:
    block = callable_node.child_by_field_name("body")
    if block is None:
        return

    m_name_node = callable_node.child_by_field_name("name")
    m_name = node_text(m_name_node) or None
    m_span = node_span(callable_node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)
    m_anns = extract_annotations(callable_node)
    is_transactional = cls_ctx.is_transactional_class or any(
        a.name in ("Transactional", "TransactionAttribute") for a in m_anns
    )

    unique_pu_hints = {hint for hint in cls_ctx.em_fields.values() if hint}
    default_pu_hint = next(iter(unique_pu_hints)) if len(unique_pu_hints) == 1 else None

    local_types: dict[str, str] = dict(cls_ctx.field_types)
    em_vars: dict[str, str | None] = dict(cls_ctx.em_fields)
    jdbc_vars: set[str] = set(cls_ctx.jdbc_fields)
    local_strings: dict[str, str] = {}
    transient_new_vars: set[str] = set()
    persisted_vars: set[str] = set()
    criteria_vars: dict[str, tuple[str, str | None]] = {}
    query_var_lines: dict[str, int] = {}

    params = callable_node.child_by_field_name("parameters")
    if params is not None:
        for param in params.named_children:
            if param.type == "formal_parameter":
                p_type = node_text(param.child_by_field_name("type"))
                p_name = node_text(param.child_by_field_name("name"))
                if p_name and p_type:
                    local_types[p_name] = p_type
                    st = simple_type_name(p_type)
                    if st == "EntityManager":
                        em_vars[p_name] = default_pu_hint
                    elif st in jdbc_receivers:
                        jdbc_vars.add(p_name)

    all_nodes = _iter_ast(block)

    for node in all_nodes:
        if node.type == "local_variable_declaration":
            raw_t = node_text(node.child_by_field_name("type"))
            simple_t = simple_type_name(raw_t)
            gen_t = generic_first_arg_type(raw_t)
            for child in node.named_children:
                if child.type != "variable_declarator":
                    continue
                vname = node_text(child.child_by_field_name("name"))
                val = child.child_by_field_name("value")
                if not vname:
                    continue
                if raw_t and raw_t != "var":
                    local_types[vname] = raw_t
                elif val is not None:
                    inferred = _infer_expr_type(val, local_types, cls_ctx, parsed.entities)
                    if inferred:
                        local_types[vname] = inferred
                        simple_t = simple_type_name(inferred)
                if simple_t == "EntityManager":
                    em_vars[vname] = default_pu_hint
                elif simple_t in jdbc_receivers:
                    jdbc_vars.add(vname)
                elif simple_t == "String" and val is not None:
                    s_val = eval_string_expr(val, constants, cls_ctx.class_name, local_strings)
                    if s_val is not None:
                        local_strings[vname] = s_val
                elif simple_t in ("CriteriaQuery", "CriteriaUpdate", "CriteriaDelete"):
                    ckind = "read" if simple_t == "CriteriaQuery" else "write"
                    ent_cand = gen_t if (gen_t and gen_t in parsed.entities) else None
                    criteria_vars[vname] = (ckind, ent_cand)
                if val is not None and val.type == "object_creation_expression":
                    transient_new_vars.add(vname)
        elif node.type == "enhanced_for_statement":
            f_type = node_text(node.child_by_field_name("type"))
            f_name = node_text(node.child_by_field_name("name"))
            if f_name and f_type:
                local_types[f_name] = f_type
        elif node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None:
                lname = node_text(left)
                if simple_type_name(local_types.get(lname, "")) == "String":
                    s_val = eval_string_expr(right, constants, cls_ctx.class_name, local_strings)
                    if s_val is not None:
                        local_strings[lname] = s_val
        elif node.type == "method_invocation":
            inv_name = node_text(node.child_by_field_name("name"))
            inv_obj = node.child_by_field_name("object")
            inv_args = node.child_by_field_name("arguments")
            if inv_name == "from" and inv_obj is not None and inv_obj.type == "identifier":
                cvar = node_text(inv_obj)
                if (
                    cvar in criteria_vars
                    and inv_args is not None
                    and inv_args.named_child_count >= 1
                ):
                    from_cls = extract_class_literal(inv_args.named_child(0))
                    if from_cls and from_cls in parsed.entities:
                        criteria_vars[cvar] = (criteria_vars[cvar][0], from_cls)
            if (
                inv_name in ("getResultList", "getSingleResult", "getResultStream", "executeUpdate")
                and inv_obj is not None
                and inv_obj.type == "identifier"
            ):
                qvar = node_text(inv_obj)
                end_row = max(
                    node.start_point.row + 1,
                    node.end_point.row + (1 if node.end_point.column > 0 else 0),
                )
                query_var_lines[qvar] = max(query_var_lines.get(qvar, 0), end_row)

    def _emit(
        kind: RawJavaOpKind,
        span: SourceSpan,
        *,
        pu_hint: str | None = default_pu_hint,
        target_entity: str | None = None,
        query_name: str | None = None,
        query_text: str | None = None,
    ) -> None:
        parsed.operations.append(
            RawJavaDbOperation(
                repo_id=cls_ctx.repo_id,
                path=cls_ctx.path,
                enclosing_class=cls_ctx.class_name,
                enclosing_class_span=cls_ctx.span,
                enclosing_method=m_name,
                enclosing_method_span=m_span,
                persistence_unit_hint=pu_hint,
                kind=kind,
                target_entity=target_entity,
                query_name=query_name,
                query_text=query_text,
                span=span,
            )
        )

    def _is_em_receiver(obj_node: Node | None) -> tuple[bool, str | None]:
        if obj_node is None:
            return False, None
        if obj_node.type == "identifier":
            name = node_text(obj_node)
            if name in em_vars:
                return True, em_vars[name]
        if obj_node.type == "field_access":
            target = node_text(obj_node.child_by_field_name("object"))
            fld = node_text(obj_node.child_by_field_name("field"))
            if target == "this" and fld in cls_ctx.em_fields:
                return True, cls_ctx.em_fields[fld]
        if obj_node.type == "method_invocation":
            called = node_text(obj_node.child_by_field_name("name"))
            ret = cls_ctx.method_return_types.get(called, "")
            if simple_type_name(ret) == "EntityManager":
                return True, default_pu_hint
        return False, None

    def _is_jdbc_receiver(obj_node: Node | None) -> bool:
        if obj_node is None:
            return False
        if obj_node.type == "identifier":
            return node_text(obj_node) in jdbc_vars
        if obj_node.type == "field_access":
            target = node_text(obj_node.child_by_field_name("object"))
            fld = node_text(obj_node.child_by_field_name("field"))
            return target == "this" and fld in cls_ctx.jdbc_fields
        return False

    def _span_with_query_execution(inv_node: Node) -> SourceSpan:
        base_span = node_span(inv_node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)
        parent = inv_node.parent
        if parent is not None and parent.type == "variable_declarator":
            qvar = node_text(parent.child_by_field_name("name"))
            if qvar in query_var_lines and query_var_lines[qvar] > base_span.end_line:
                return make_span(
                    cls_ctx.repo_id,
                    cls_ctx.commit_sha,
                    cls_ctx.path,
                    base_span.start_line,
                    query_var_lines[qvar],
                )
        return base_span

    def _resolve_panache_target(inv_obj: Node | None) -> str | None:
        if inv_obj is None:
            return cls_ctx.panache_target_entity
        obj_ident = node_text(inv_obj).rsplit(".", 1)[-1]
        if obj_ident == "this":
            return cls_ctx.panache_target_entity
        if obj_ident in parsed.entities and parsed.entities[obj_ident].is_panache:
            return parsed.entities[obj_ident].class_name
        if obj_ident in parsed.classes and parsed.classes[obj_ident].panache_target_entity:
            return parsed.classes[obj_ident].panache_target_entity
        obj_type = _infer_expr_type(inv_obj, local_types, cls_ctx, parsed.entities)
        st = simple_type_name(obj_type) if obj_type else ""
        if st in parsed.entities and parsed.entities[st].is_panache:
            return parsed.entities[st].class_name
        if st in parsed.classes and parsed.classes[st].panache_target_entity:
            return parsed.classes[st].panache_target_entity
        return None

    em_entity_ops: dict[str, RawJavaOpKind] = {
        **{m: "jpa_persist" for m in em_rules.entity_persist},
        **{m: "jpa_merge" for m in em_rules.entity_merge},
        **{m: "jpa_remove" for m in em_rules.entity_remove},
        **{m: "jpa_refresh" for m in em_rules.entity_refresh},
    }

    for node in all_nodes:
        if node.type != "method_invocation":
            continue
        inv_name = node_text(node.child_by_field_name("name"))
        inv_obj = node.child_by_field_name("object")
        inv_args = node.child_by_field_name("arguments")
        arg0 = (
            inv_args.named_child(0)
            if inv_args is not None and inv_args.named_child_count >= 1
            else None
        )
        span = node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)

        is_em, pu_hint = _is_em_receiver(inv_obj)
        if is_em:
            if inv_name in em_rules.find_read:
                cls_lit = extract_class_literal(arg0)
                if cls_lit and cls_lit in parsed.entities:
                    _emit("jpa_find", span, pu_hint=pu_hint, target_entity=cls_lit)
                else:
                    _emit("unknown_operation", span, pu_hint=pu_hint)
            elif inv_name in em_entity_ops:
                if arg0 is not None and arg0.type == "identifier":
                    persisted_vars.add(node_text(arg0))
                ent_type = _infer_expr_type(arg0, local_types, cls_ctx, parsed.entities)
                simple_ent = simple_type_name(ent_type) if ent_type else None
                if simple_ent and simple_ent in parsed.entities:
                    _emit(em_entity_ops[inv_name], span, pu_hint=pu_hint, target_entity=simple_ent)
                else:
                    _emit("unknown_operation", span, pu_hint=pu_hint)
            elif inv_name in em_rules.named_query:
                q_name = eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                q_span = _span_with_query_execution(node)
                if q_name:
                    _emit("jpa_named_query", q_span, pu_hint=pu_hint, query_name=q_name)
                else:
                    _emit("unknown_operation", q_span, pu_hint=pu_hint)
            elif inv_name in em_rules.jpql_query:
                q_span = _span_with_query_execution(node)
                if (
                    arg0 is not None
                    and arg0.type == "identifier"
                    and node_text(arg0) in criteria_vars
                ):
                    ckind, cent = criteria_vars[node_text(arg0)]
                    if cent:
                        _emit(
                            "jpa_criteria_read" if ckind == "read" else "jpa_criteria_write",
                            q_span,
                            pu_hint=pu_hint,
                            target_entity=cent,
                        )
                    else:
                        _emit("unknown_operation", q_span, pu_hint=pu_hint)
                else:
                    q_text = eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                    if q_text is not None:
                        _emit("jpa_query", q_span, pu_hint=pu_hint, query_text=q_text)
                    else:
                        _emit("unknown_operation", q_span, pu_hint=pu_hint)
            elif inv_name in em_rules.native_query:
                q_span = _span_with_query_execution(node)
                q_text = eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                if q_text is not None:
                    _emit("jpa_native_query", q_span, pu_hint=pu_hint, query_text=q_text)
                else:
                    _emit("unknown_operation", q_span, pu_hint=pu_hint)
            continue

        if inv_name in panache_reads or inv_name in panache_writes:
            panache_target = _resolve_panache_target(inv_obj)
            if panache_target and panache_target in parsed.entities:
                if inv_obj is not None and inv_obj.type == "identifier":
                    persisted_vars.add(node_text(inv_obj))
                if arg0 is not None and arg0.type == "identifier" and inv_name in panache_writes:
                    persisted_vars.add(node_text(arg0))
                p_kind: RawJavaOpKind = (
                    "panache_read" if inv_name in panache_reads else "panache_write"
                )
                _emit(p_kind, span, target_entity=panache_target)
                continue

        if _is_jdbc_receiver(inv_obj) and inv_name in jdbc_methods and arg0 is not None:
            sql_str = eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
            if sql_str is not None:
                j_kind: RawJavaOpKind = (
                    "jdbc_update" if inv_name == "executeUpdate" else "jdbc_query"
                )
                _emit(j_kind, span, query_text=sql_str)
            else:
                _emit("unknown_operation", span)

    class_uses_persistence = bool(cls_ctx.em_fields)
    if is_transactional and class_uses_persistence:
        for node in all_nodes:
            if node.type == "method_invocation":
                inv_name = node_text(node.child_by_field_name("name"))
                inv_obj = node.child_by_field_name("object")
                inv_args = node.child_by_field_name("arguments")
                if (
                    inv_obj is not None
                    and inv_name.startswith("set")
                    and len(inv_name) > 3
                    and inv_args is not None
                    and inv_args.named_child_count >= 1
                ):
                    if inv_obj.type == "identifier":
                        vname = node_text(inv_obj)
                        if vname in transient_new_vars or vname in persisted_vars:
                            continue
                        if params is not None and any(
                            node_text(p.child_by_field_name("name")) == vname
                            for p in params.named_children
                            if p.type == "formal_parameter"
                        ):
                            continue
                    ent_t = _infer_expr_type(inv_obj, local_types, cls_ctx, parsed.entities)
                    st = simple_type_name(ent_t) if ent_t else None
                    if st and st in parsed.entities:
                        _emit(
                            "jpa_dirty_write",
                            node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path),
                            target_entity=st,
                        )
            elif node.type == "assignment_expression":
                left = node.child_by_field_name("left")
                if left is not None and left.type == "field_access":
                    obj = left.child_by_field_name("object")
                    if obj is not None and obj.type == "identifier":
                        vname = node_text(obj)
                        if vname in transient_new_vars or vname in persisted_vars:
                            continue
                        if params is not None and any(
                            node_text(p.child_by_field_name("name")) == vname
                            for p in params.named_children
                            if p.type == "formal_parameter"
                        ):
                            continue
                        ent_t = _infer_expr_type(obj, local_types, cls_ctx, parsed.entities)
                        st = simple_type_name(ent_t) if ent_t else None
                        if st and st in parsed.entities:
                            _emit(
                                "jpa_dirty_write",
                                node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path),
                                target_entity=st,
                            )


def _infer_expr_type(
    node: Node | None,
    local_types: dict[str, str],
    cls_ctx: ClassAstContext,
    entities: dict[str, JpaEntityMeta],
) -> str | None:
    if node is None:
        return None
    ntype = node.type
    if ntype == "identifier":
        return local_types.get(node_text(node))
    if ntype == "parenthesized_expression":
        inner = node.named_child(0) if node.named_child_count else None
        return _infer_expr_type(inner, local_types, cls_ctx, entities)
    if ntype == "cast_expression":
        t_node = node.child_by_field_name("type")
        return node_text(t_node) if t_node is not None else None
    if ntype == "object_creation_expression":
        t_node = node.child_by_field_name("type")
        return node_text(t_node) if t_node is not None else None
    if ntype == "field_access":
        obj = node_text(node.child_by_field_name("object"))
        fld = node_text(node.child_by_field_name("field"))
        if obj == "this":
            return cls_ctx.field_types.get(fld)
    if ntype == "method_invocation":
        mname = node_text(node.child_by_field_name("name"))
        obj = node.child_by_field_name("object")
        args = node.child_by_field_name("arguments")
        if mname in ("find", "getReference") and args is not None and args.named_child_count >= 1:
            return extract_class_literal(args.named_child(0))
        if mname == "merge" and args is not None and args.named_child_count >= 1:
            return _infer_expr_type(args.named_child(0), local_types, cls_ctx, entities)
        if obj is None or node_text(obj) == "this":
            return cls_ctx.method_return_types.get(mname)
        owner_type = _infer_expr_type(obj, local_types, cls_ctx, entities)
        simple_owner = simple_type_name(owner_type) if owner_type else None
        if simple_owner and simple_owner in entities:
            prop = _getter_property_name(mname)
            if prop and prop in entities[simple_owner].field_relations:
                return entities[simple_owner].field_relations[prop].target_type
    return None
