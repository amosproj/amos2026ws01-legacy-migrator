"""Pass 1 Java entity, constant, Panache, and orm.xml metadata scanner."""

from __future__ import annotations

from tree_sitter import Node

from migration_assistant.adapters.outbound.database.java_tree_helpers import (
    AnnotationInfo,
    ClassAstContext,
    ParsedJavaComponent,
    _extract_interfaces,
    _getter_property_name,
    _parse_annotation,
    _walk_named_declarations,
    eval_string_expr,
    extract_annotations,
    extract_class_literal,
    generic_first_arg_type,
    java_tree_sitter_parser,
    node_span,
    node_text,
    simple_type_name,
)
from migration_assistant.application.ports.database_extraction import XmlConfigParser
from migration_assistant.domain.database import (
    DatabaseRulesCatalog,
    EntityFieldRelation,
    JpaEntityMeta,
    NamedQueryDef,
    NormalizedSourceFile,
    XmlElement,
    make_span,
)
from shared_contracts.records import TableNamingSource
from shared_contracts.source_span import SourceSpan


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


def scan_java_entities_and_classes(
    java_files: list[tuple[str, str, str, str]],
    *,
    rules: DatabaseRulesCatalog,
) -> tuple[ParsedJavaComponent, dict[str, str], list[ClassAstContext]]:
    """Run Pass 1: parse Java files and collect string constants, entities, and class contexts."""
    ann_rules = rules.jpa.annotations
    managed_bean_scopes = set(ann_rules.managed_bean_scopes)
    panache_bases = set(rules.quarkus.panache.base_types)
    jdbc_receivers = set(rules.jdbc_api.receiver_type_hints)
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
            is_transactional_class = bool(managed_bean_scopes & set(ann_by_name))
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
                if simple_type_name(raw_supert) in panache_bases:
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

    return result, constants, parsed_classes


def apply_orm_xml_mappings(
    orm_files: list[NormalizedSourceFile],
    parsed_java: ParsedJavaComponent,
    *,
    xml_parser: XmlConfigParser,
    rules: DatabaseRulesCatalog,
) -> None:
    """Apply JPA ``orm.xml`` and ``<mapping-file>`` entity/table/query overrides."""
    tags = rules.jpa.xml_tags

    for src in orm_files:
        root = xml_parser.parse(src.content)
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
