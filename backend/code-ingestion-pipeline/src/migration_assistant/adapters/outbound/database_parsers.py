"""Facade over library-backed database syntax parsers (sqlglot, javaproperties, python-dotenv)."""

from __future__ import annotations

from collections.abc import Mapping

from migration_assistant.adapters.outbound.database.java_ast import (
    ParsedJavaComponent,
    RawJavaDbOperation,
    parse_java_database_facts,
)
from migration_assistant.adapters.outbound.database.syntax_parsers import (
    DotenvConfigParser,
    ExpatXmlConfigParser,
    JavaPropertiesConfigParser,
    PyYamlComposeParser,
    SqlglotQueryParser,
)
from migration_assistant.domain.database import (
    AnalyzedQuery,
    ComposeDatastoreService,
    DatabaseRulesCatalog,
    EntityFieldRelation,
    EnvValue,
    JpaEntityMeta,
    JpqlResolution,
    KeyValueEntry,
    NamedQueryDef,
    ParsedJdbcUrl,
    ResolvedText,
    SqlTableRef,
    XmlElement,
    active_properties_map,
    load_database_rules,
    make_span,
    parse_jdbc_url,
    resolve_placeholders,
)

_DEFAULT_QUERY_PARSER = SqlglotQueryParser()
_DEFAULT_PROPERTIES_PARSER = JavaPropertiesConfigParser()
_DEFAULT_DOTENV_PARSER = DotenvConfigParser()
_DEFAULT_XML_PARSER = ExpatXmlConfigParser()
_DEFAULT_COMPOSE_PARSER = PyYamlComposeParser()


def parse_xml_elements(content: str) -> XmlElement | None:
    return _DEFAULT_XML_PARSER.parse(content)


def parse_key_value_file(content: str, *, is_env_file: bool = False) -> list[KeyValueEntry]:
    if is_env_file:
        return _DEFAULT_DOTENV_PARSER.parse(content)
    return _DEFAULT_PROPERTIES_PARSER.parse(content)


def parse_compose_datastores(
    content: str,
    *,
    repo_id: str,
    commit_sha: str,
    path: str,
    rules: DatabaseRulesCatalog | None = None,
) -> list[ComposeDatastoreService]:
    return _DEFAULT_COMPOSE_PARSER.parse_datastores(
        content, repo_id=repo_id, commit_sha=commit_sha, path=path, rules=rules
    )


def split_sql_statements_with_lines(content: str) -> list[tuple[str, int, int]]:
    return _DEFAULT_QUERY_PARSER.split_script(content)


def analyze_sql_statement(sql: str, *, is_script_file: bool = False) -> AnalyzedQuery | None:
    return _DEFAULT_QUERY_PARSER.analyze_sql(sql, is_script_file=is_script_file)


def analyze_jpql_statement(
    jpql: str,
    entities_by_name: Mapping[str, JpaEntityMeta],
) -> JpqlResolution:
    return _DEFAULT_QUERY_PARSER.analyze_jpql(jpql, entities_by_name)


__all__ = [
    "AnalyzedQuery",
    "ComposeDatastoreService",
    "DatabaseRulesCatalog",
    "DotenvConfigParser",
    "EntityFieldRelation",
    "EnvValue",
    "ExpatXmlConfigParser",
    "JavaPropertiesConfigParser",
    "JpaEntityMeta",
    "JpqlResolution",
    "KeyValueEntry",
    "NamedQueryDef",
    "ParsedJavaComponent",
    "ParsedJdbcUrl",
    "PyYamlComposeParser",
    "RawJavaDbOperation",
    "ResolvedText",
    "SqlTableRef",
    "SqlglotQueryParser",
    "XmlElement",
    "active_properties_map",
    "analyze_jpql_statement",
    "analyze_sql_statement",
    "load_database_rules",
    "make_span",
    "parse_compose_datastores",
    "parse_java_database_facts",
    "parse_jdbc_url",
    "parse_key_value_file",
    "parse_xml_elements",
    "resolve_placeholders",
    "split_sql_statements_with_lines",
]
