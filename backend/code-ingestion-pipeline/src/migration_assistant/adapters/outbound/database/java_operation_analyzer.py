"""Pass 2 Java callable analyzer for JPA, Panache, JDBC, and dirty-checking operations."""

from __future__ import annotations

from tree_sitter import Node

from migration_assistant.adapters.outbound.database.java_tree_helpers import (
    ClassAstContext,
    ParsedJavaComponent,
    RawJavaDbOperation,
    RawJavaOpKind,
    _getter_property_name,
    _iter_ast,
    eval_string_expr,
    extract_annotations,
    extract_class_literal,
    generic_first_arg_type,
    node_span,
    node_text,
    simple_type_name,
)
from migration_assistant.domain.database import (
    EntityManagerMethodRules,
    JpaEntityMeta,
    make_span,
)
from shared_contracts.source_span import SourceSpan


def analyze_callable(
    cls_ctx: ClassAstContext,
    callable_node: Node,
    constants: dict[str, str],
    parsed: ParsedJavaComponent,
    *,
    em_rules: EntityManagerMethodRules,
    panache_reads: set[str],
    panache_writes: set[str],
    jdbc_receivers: set[str],
    jdbc_methods: set[str],
) -> None:
    """Extract raw database operations from a single Java method or constructor."""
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
