"""JPA / Jakarta Persistence and JDBC database access adapter (#183)."""

from __future__ import annotations

from typing import Literal

from migration_assistant.adapters.outbound.database.java_ast import (
    ParsedJavaComponent,
    RawJavaDbOperation,
    get_or_parse_component_java,
    resolve_entity_table_metadata,
)
from migration_assistant.adapters.outbound.database.syntax_parsers import (
    ExpatXmlConfigParser,
    SqlglotQueryParser,
)
from migration_assistant.application.ports.database_extraction import (
    DatabaseAccessAdapter,
    QuerySyntaxParser,
    XmlConfigParser,
)
from migration_assistant.domain.database import (
    ComponentAccessInput,
    ComponentAccessOutput,
    ExtractedAccessOperation,
    ExtractedTableMapping,
)
from shared_contracts.records import DatabaseAccessKind
from shared_contracts.source_span import SourceSpan

_JPA_ENTITY_OP_KINDS = frozenset(
    {
        "jpa_find",
        "jpa_refresh",
        "jpa_criteria_read",
        "jpa_persist",
        "jpa_merge",
        "jpa_remove",
        "jpa_dirty_write",
        "jpa_criteria_write",
    }
)
_JPA_READ_OP_KINDS = frozenset({"jpa_find", "jpa_refresh", "jpa_criteria_read"})
_PANACHE_OP_KINDS = frozenset({"panache_read", "panache_write"})


class JpaAccessAdapter(DatabaseAccessAdapter):
    """Extracts JPA/Jakarta entity mappings, ``EntityManager`` operations, JPQL/SQL, and JDBC."""

    adapter_name = "jpa-persistence"

    def __init__(
        self,
        query_parser: QuerySyntaxParser | None = None,
        xml_parser: XmlConfigParser | None = None,
    ) -> None:
        self._query_parser = query_parser or SqlglotQueryParser()
        self._xml_parser = xml_parser or ExpatXmlConfigParser()

    def extract_access(self, ctx: ComponentAccessInput) -> ComponentAccessOutput:
        parsed_java = get_or_parse_component_java(
            ctx.files,
            ctx.shared_cache,
            rules=ctx.rules,
            xml_parser=self._xml_parser,
        )
        output = ComponentAccessOutput()
        unique_entities = {ent.class_name: ent for ent in parsed_java.entities.values()}

        # 1. Entity, @JoinTable, and @SecondaryTable mapping declarations (mapping_only).
        for cname, ent in sorted(unique_entities.items()):
            t_name, t_schema, t_source = resolve_entity_table_metadata(ent, parsed_java.entities)
            aliases = (ent.entity_name,) if ent.entity_name != cname else ()
            output.mappings.append(
                ExtractedTableMapping(
                    table_name=t_name,
                    schema_name=t_schema,
                    naming_source=t_source,
                    entity_name=cname,
                    alias_entity_names=aliases,
                    operation="entity_mapping",
                    source_span=ent.span,
                    enclosing_class=cname,
                    enclosing_class_span=ent.span,
                    is_primary_entity_table=True,
                )
            )
            for jt_name, jt_span in ent.join_tables:
                output.mappings.append(
                    ExtractedTableMapping(
                        table_name=jt_name,
                        schema_name=t_schema,
                        naming_source="explicit",
                        entity_name=cname,
                        alias_entity_names=(),
                        operation="join_table_mapping",
                        source_span=jt_span,
                        extra_spans=(ent.span,),
                        enclosing_class=cname,
                        enclosing_class_span=ent.span,
                        is_primary_entity_table=False,
                    )
                )
            for st_name, st_span in ent.secondary_tables:
                output.mappings.append(
                    ExtractedTableMapping(
                        table_name=st_name,
                        schema_name=t_schema,
                        naming_source="explicit",
                        entity_name=cname,
                        alias_entity_names=(),
                        operation="secondary_table_mapping",
                        source_span=st_span,
                        extra_spans=(ent.span,),
                        enclosing_class=cname,
                        enclosing_class_span=ent.span,
                        is_primary_entity_table=False,
                    )
                )

        # 2. JPA EntityManager, Criteria, NamedQuery, native query, and JDBC operations.
        invoked_named_queries: set[str] = set()
        for op in parsed_java.operations:
            if op.kind in _PANACHE_OP_KINDS:
                # Handled by QuarkusPanacheAccessAdapter.
                continue

            if op.kind in _JPA_ENTITY_OP_KINDS:
                akind: DatabaseAccessKind = "read" if op.kind in _JPA_READ_OP_KINDS else "write"
                if op.target_entity and op.target_entity in parsed_java.entities:
                    output.operations.append(
                        ExtractedAccessOperation(
                            access_kind=akind,
                            operation=op.kind,
                            source_span=op.span,
                            target_entity=op.target_entity,
                            persistence_unit_hint=op.persistence_unit_hint,
                            enclosing_class=op.enclosing_class,
                            enclosing_class_span=op.enclosing_class_span,
                            enclosing_method=op.enclosing_method,
                            enclosing_method_span=op.enclosing_method_span,
                        )
                    )
                else:
                    output.operations.append(
                        ExtractedAccessOperation(
                            access_kind="unknown",
                            operation="unresolved_entity_operation",
                            source_span=op.span,
                            persistence_unit_hint=op.persistence_unit_hint,
                            enclosing_class=op.enclosing_class,
                            enclosing_class_span=op.enclosing_class_span,
                            enclosing_method=op.enclosing_method,
                            enclosing_method_span=op.enclosing_method_span,
                        )
                    )
                continue

            if op.kind == "jpa_named_query":
                qname = op.query_name or ""
                nq_def = parsed_java.named_queries.get(qname)
                if nq_def is None:
                    output.operations.append(
                        ExtractedAccessOperation(
                            access_kind="unknown",
                            operation="unresolved_named_query",
                            source_span=op.span,
                            query_name=qname or None,
                            persistence_unit_hint=op.persistence_unit_hint,
                            enclosing_class=op.enclosing_class,
                            enclosing_class_span=op.enclosing_class_span,
                            enclosing_method=op.enclosing_method,
                            enclosing_method_span=op.enclosing_method_span,
                        )
                    )
                    continue
                invoked_named_queries.add(qname)
                self._emit_query_operations(
                    output=output,
                    op=op,
                    query_text=nq_def.query,
                    is_native=nq_def.is_native,
                    operation_label=(
                        "jpa_named_native_query" if nq_def.is_native else "jpa_named_query"
                    ),
                    extra_spans=(nq_def.span,),
                    query_name=qname,
                    parsed_java=parsed_java,
                )
                continue

            if op.kind == "jpa_query":
                self._emit_query_operations(
                    output=output,
                    op=op,
                    query_text=op.query_text or "",
                    is_native=False,
                    operation_label="jpa_query",
                    extra_spans=(),
                    query_name=None,
                    parsed_java=parsed_java,
                )
                continue

            if op.kind in ("jpa_native_query", "jdbc_query", "jdbc_update"):
                self._emit_query_operations(
                    output=output,
                    op=op,
                    query_text=op.query_text or "",
                    is_native=True,
                    operation_label=op.kind,
                    extra_spans=(),
                    query_name=None,
                    parsed_java=parsed_java,
                )
                continue

            output.operations.append(
                ExtractedAccessOperation(
                    access_kind="unknown",
                    operation="unresolved_operation",
                    source_span=op.span,
                    persistence_unit_hint=op.persistence_unit_hint,
                    enclosing_class=op.enclosing_class,
                    enclosing_class_span=op.enclosing_class_span,
                    enclosing_method=op.enclosing_method,
                    enclosing_method_span=op.enclosing_method_span,
                )
            )

        # 3. Uninvoked @NamedQuery / @NamedNativeQuery declarations remain mapping_only.
        for qname, nq_def in sorted(parsed_java.named_queries.items()):
            if qname in invoked_named_queries:
                continue
            if nq_def.is_native:
                analyzed = self._query_parser.analyze_sql(nq_def.query, is_script_file=False)
                if analyzed and analyzed.tables:
                    for tref in analyzed.tables:
                        output.operations.append(
                            ExtractedAccessOperation(
                                access_kind="mapping_only",
                                operation="named_query_declaration",
                                source_span=nq_def.span,
                                table_name=tref.name,
                                schema_name=tref.schema_name,
                                naming_source="sql",
                                target_entity=nq_def.owner_class,
                                query_name=qname,
                                enclosing_class=nq_def.owner_class,
                                enclosing_class_span=nq_def.span if nq_def.owner_class else None,
                            )
                        )
            else:
                jpql_res = self._query_parser.analyze_jpql(nq_def.query, parsed_java.entities)
                for ename in jpql_res.entity_names:
                    if ename in parsed_java.entities:
                        output.operations.append(
                            ExtractedAccessOperation(
                                access_kind="mapping_only",
                                operation="named_query_declaration",
                                source_span=nq_def.span,
                                target_entity=ename,
                                query_name=qname,
                                enclosing_class=nq_def.owner_class,
                                enclosing_class_span=nq_def.span if nq_def.owner_class else None,
                            )
                        )

        return output

    def _emit_query_operations(
        self,
        *,
        output: ComponentAccessOutput,
        op: RawJavaDbOperation,
        query_text: str,
        is_native: bool,
        operation_label: str,
        extra_spans: tuple[SourceSpan, ...],
        query_name: str | None,
        parsed_java: ParsedJavaComponent,
    ) -> None:
        if is_native:
            analyzed = self._query_parser.analyze_sql(query_text, is_script_file=False)
            if analyzed is None or not analyzed.tables or analyzed.access_kind == "unknown":
                output.operations.append(
                    ExtractedAccessOperation(
                        access_kind="unknown",
                        operation=f"unresolved_{operation_label}",
                        source_span=op.span,
                        extra_spans=extra_spans,
                        query_name=query_name,
                        persistence_unit_hint=op.persistence_unit_hint,
                        enclosing_class=op.enclosing_class,
                        enclosing_class_span=op.enclosing_class_span,
                        enclosing_method=op.enclosing_method,
                        enclosing_method_span=op.enclosing_method_span,
                    )
                )
                return
            for tref in analyzed.tables:
                output.operations.append(
                    ExtractedAccessOperation(
                        access_kind=analyzed.access_kind,
                        operation=operation_label,
                        source_span=op.span,
                        extra_spans=extra_spans,
                        table_name=tref.name,
                        schema_name=tref.schema_name,
                        naming_source="sql",
                        query_name=query_name,
                        persistence_unit_hint=op.persistence_unit_hint,
                        enclosing_class=op.enclosing_class,
                        enclosing_class_span=op.enclosing_class_span,
                        enclosing_method=op.enclosing_method,
                        enclosing_method_span=op.enclosing_method_span,
                    )
                )
            return

        jpql_res = self._query_parser.analyze_jpql(query_text, parsed_java.entities)
        if jpql_res.access_kind == "unknown" or not jpql_res.entity_names:
            output.operations.append(
                ExtractedAccessOperation(
                    access_kind="unknown",
                    operation=f"unresolved_{operation_label}",
                    source_span=op.span,
                    extra_spans=extra_spans,
                    query_name=query_name,
                    persistence_unit_hint=op.persistence_unit_hint,
                    enclosing_class=op.enclosing_class,
                    enclosing_class_span=op.enclosing_class_span,
                    enclosing_method=op.enclosing_method,
                    enclosing_method_span=op.enclosing_method_span,
                )
            )
            return

        akind: Literal["read", "write"] = "read" if jpql_res.access_kind == "read" else "write"
        for ename in jpql_res.entity_names:
            output.operations.append(
                ExtractedAccessOperation(
                    access_kind=akind,
                    operation=operation_label,
                    source_span=op.span,
                    extra_spans=extra_spans,
                    target_entity=ename,
                    query_name=query_name,
                    persistence_unit_hint=op.persistence_unit_hint,
                    enclosing_class=op.enclosing_class,
                    enclosing_class_span=op.enclosing_class_span,
                    enclosing_method=op.enclosing_method,
                    enclosing_method_span=op.enclosing_method_span,
                )
            )
        for jt_name in jpql_res.extra_join_tables:
            output.operations.append(
                ExtractedAccessOperation(
                    access_kind=akind,
                    operation=operation_label,
                    source_span=op.span,
                    extra_spans=extra_spans,
                    table_name=jt_name,
                    schema_name=None,
                    naming_source="explicit",
                    query_name=query_name,
                    persistence_unit_hint=op.persistence_unit_hint,
                    enclosing_class=op.enclosing_class,
                    enclosing_class_span=op.enclosing_class_span,
                    enclosing_method=op.enclosing_method,
                    enclosing_method_span=op.enclosing_method_span,
                )
            )
