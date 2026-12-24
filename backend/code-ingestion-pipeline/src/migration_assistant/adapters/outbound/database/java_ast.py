"""Shared Tree-sitter Java AST & JPA XML metadata indexer for Java database adapters (#183).

Cached once per component inside ``cache.java_component_index`` so
``JpaAccessAdapter``, ``QuarkusPanacheAccessAdapter``, and future Java adapters
(such as ``QuarkusJakartaNoSqlAdapter`` or ``SpringDataAdapter``) share parsed
ASTs, string constants, class hierarchies, and entity metadata without re-parsing.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from migration_assistant.adapters.outbound.database.java_entity_scanner import (
    apply_orm_xml_mappings,
    resolve_entity_table_metadata,
    scan_java_entities_and_classes,
)
from migration_assistant.adapters.outbound.database.java_operation_analyzer import (
    analyze_callable,
)
from migration_assistant.adapters.outbound.database.java_tree_helpers import (
    ParsedJavaComponent,
    RawJavaDbOperation,
    RawJavaOpKind,
)
from migration_assistant.application.ports.database_extraction import XmlConfigParser
from migration_assistant.domain.database import (
    ComponentExtractionCache,
    DatabaseRulesCatalog,
    NormalizedSourceFile,
)

__all__ = [
    "ParsedJavaComponent",
    "RawJavaDbOperation",
    "RawJavaOpKind",
    "apply_orm_xml_mappings",
    "get_or_parse_component_java",
    "parse_java_database_facts",
    "resolve_entity_table_metadata",
]


def parse_java_database_facts(
    java_files: list[tuple[str, str, str, str]],
    *,
    rules: DatabaseRulesCatalog,
) -> ParsedJavaComponent:
    """Two-pass Tree-sitter extraction over (repo_id, commit_sha, path, content) Java files."""
    result, constants, parsed_classes = scan_java_entities_and_classes(java_files, rules=rules)

    em_rules = rules.jpa.entity_manager_methods
    panache_reads = set(rules.quarkus.panache.read_methods)
    panache_writes = set(rules.quarkus.panache.write_methods)
    jdbc_receivers = set(rules.jdbc_api.receiver_type_hints)
    jdbc_methods = set(rules.jdbc_api.statement_methods)

    for cls_ctx in parsed_classes:
        body = cls_ctx.node.child_by_field_name("body")
        if body is None:
            continue
        for member in body.named_children:
            if member.type not in ("method_declaration", "constructor_declaration"):
                continue
            analyze_callable(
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


def get_or_parse_component_java(
    files: list[NormalizedSourceFile],
    cache: ComponentExtractionCache,
    *,
    rules: DatabaseRulesCatalog,
    xml_parser: XmlConfigParser,
) -> ParsedJavaComponent:
    """Parse (or reuse cached) Java AST + JPA orm.xml mappings for one component."""
    cached = cache.java_component_index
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
    referenced_names = {PurePosixPath(str(mf)).name for mf in cache.jpa_mapping_files}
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

    cache.java_component_index = parsed
    return parsed
