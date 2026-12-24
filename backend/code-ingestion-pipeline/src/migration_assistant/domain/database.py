"""Domain models, typed Python rule catalog, and helpers for database extraction (#183)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from app.graph_schema.models import normalize_path
from shared_contracts.records import (
    DatabaseAccessKind,
    DatastoreResolutionStatus,
    TableNamingSource,
)
from shared_contracts.source_span import SourceSpan

PLACEHOLDER_RE = re.compile(r"\$\{([^}]+)\}")
JDBC_PREFIX = "jdbc:"
NON_JDBC_URI_DEFAULT_PORTS: dict[str, int | None] = {
    "mongodb": 27017,
    "mongodb+srv": None,
    "redis": 6379,
    "rediss": 6379,
    "couchbase": 8091,
    "cassandra": 9042,
}


def make_span(
    repo_id: str, commit_sha: str, path: str, start_line: int, end_line: int
) -> SourceSpan:
    """Create a normalized 1-based SourceSpan."""
    start = max(1, start_line)
    end = max(start, end_line)
    return SourceSpan(
        repo_id=repo_id,
        commit_sha=commit_sha,
        path=normalize_path(path),
        start_line=start,
        end_line=end,
    )


# ---------------------------------------------------------------------------
# 1. Typed Python rules catalog models
# ---------------------------------------------------------------------------


def _default_jdbc_vendors() -> dict[str, JdbcVendorRule]:
    return {
        "postgresql": JdbcVendorRule(kind="postgresql", default_port=5432, embedded=False),
        "postgres": JdbcVendorRule(kind="postgresql", default_port=5432, embedded=False),
        "db2": JdbcVendorRule(kind="db2", default_port=50000, embedded=False),
        "mysql": JdbcVendorRule(kind="mysql", default_port=3306, embedded=False),
        "mariadb": JdbcVendorRule(kind="mariadb", default_port=3306, embedded=False),
        "sqlserver": JdbcVendorRule(kind="sqlserver", default_port=1433, embedded=False),
        "oracle": JdbcVendorRule(kind="oracle", default_port=1521, embedded=False),
        "h2": JdbcVendorRule(kind="h2", default_port=None, embedded=True),
        "derby": JdbcVendorRule(kind="derby", default_port=None, embedded=True),
        "sqlite": JdbcVendorRule(kind="sqlite", default_port=None, embedded=True),
    }


def _default_liberty_vendor_keywords() -> dict[str, str]:
    return {
        "db2": "db2",
        "postgres": "postgresql",
        "derby": "derby",
        "mysql": "mysql",
        "mariadb": "mariadb",
    }


def _default_standalone_image_vendor_keywords() -> dict[str, str]:
    return {
        "db2": "db2",
        "postgres": "postgresql",
        "mysql": "mysql",
        "mariadb": "mariadb",
    }


def _default_standalone_env_database_keys() -> dict[str, tuple[str, ...]]:
    return {
        "db2": ("DBNAME",),
        "postgresql": ("POSTGRES_DB",),
        "mysql": ("MYSQL_DATABASE",),
        "mariadb": ("MARIADB_DATABASE",),
    }


class _StrictRuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class JdbcVendorRule(_StrictRuleModel):
    kind: str
    default_port: int | None = None
    embedded: bool = False


class LibertyRules(_StrictRuleModel):
    server_xml_names: tuple[str, ...] = ("server.xml",)
    env_file_names: tuple[str, ...] = ("server.env",)
    bootstrap_file_names: tuple[str, ...] = ("bootstrap.properties",)
    jndi_prefixes_to_strip: tuple[str, ...] = ("java:comp/env/",)
    vendor_keywords: dict[str, str] = Field(default_factory=_default_liberty_vendor_keywords)


class JpaXmlTagRules(_StrictRuleModel):
    entity: str = "entity"
    embeddable: str = "embeddable"
    table: str = "table"
    secondary_table: str = "secondary-table"
    join_tables: tuple[str, ...] = ("join-table", "collection-table")
    named_query: str = "named-query"
    named_native_query: str = "named-native-query"


class JpaAnnotationRules(_StrictRuleModel):
    entity: str = "Entity"
    embeddable: str = "Embeddable"
    table: str = "Table"
    secondary_table: str = "SecondaryTable"
    join_table: str = "JoinTable"
    collection_table: str = "CollectionTable"
    inheritance: str = "Inheritance"
    named_query: str = "NamedQuery"
    named_queries: str = "NamedQueries"
    named_native_query: str = "NamedNativeQuery"
    named_native_queries: str = "NamedNativeQueries"
    persistence_context: tuple[str, ...] = ("PersistenceContext", "PersistenceUnit")
    managed_bean_scopes: tuple[str, ...] = (
        "Transactional",
        "Stateless",
        "Stateful",
        "Singleton",
        "ApplicationScoped",
        "RequestScoped",
    )
    relation_fields: tuple[str, ...] = (
        "OneToMany",
        "ManyToMany",
        "OneToOne",
        "ManyToOne",
        "ElementCollection",
    )


class EntityManagerMethodRules(_StrictRuleModel):
    find_read: tuple[str, ...] = ("find", "getReference")
    entity_refresh: tuple[str, ...] = ("refresh",)
    entity_persist: tuple[str, ...] = ("persist",)
    entity_merge: tuple[str, ...] = ("merge",)
    entity_remove: tuple[str, ...] = ("remove",)
    named_query: tuple[str, ...] = ("createNamedQuery",)
    jpql_query: tuple[str, ...] = ("createQuery",)
    native_query: tuple[str, ...] = ("createNativeQuery",)


class JpaRules(_StrictRuleModel):
    persistence_xml_names: tuple[str, ...] = ("persistence.xml",)
    default_orm_xml_suffix: str = "META-INF/orm.xml"
    jdbc_url_properties: tuple[str, ...] = (
        "javax.persistence.jdbc.url",
        "jakarta.persistence.jdbc.url",
        "hibernate.connection.url",
    )
    schema_generation_properties: tuple[str, ...] = (
        "eclipselink.ddl-generation",
        "javax.persistence.schema-generation.database.action",
        "jakarta.persistence.schema-generation.database.action",
        "hibernate.hbm2ddl.auto",
    )
    schema_generation_inactive_values: tuple[str, ...] = ("", "none", "validate")
    xml_tags: JpaXmlTagRules = Field(default_factory=JpaXmlTagRules)
    annotations: JpaAnnotationRules = Field(default_factory=JpaAnnotationRules)
    entity_manager_methods: EntityManagerMethodRules = Field(
        default_factory=EntityManagerMethodRules
    )


class PanacheRules(_StrictRuleModel):
    base_types: tuple[str, ...] = (
        "PanacheEntity",
        "PanacheEntityBase",
        "PanacheRepository",
        "PanacheRepositoryBase",
    )
    read_methods: tuple[str, ...] = (
        "findById",
        "findByIdOptional",
        "find",
        "list",
        "listAll",
        "stream",
        "streamAll",
        "count",
    )
    write_methods: tuple[str, ...] = (
        "persist",
        "persistAndFlush",
        "delete",
        "deleteAll",
        "deleteById",
        "update",
    )


class QuarkusRules(_StrictRuleModel):
    config_file_names: tuple[str, ...] = (
        "application.properties",
        "microprofile-config.properties",
    )
    active_override_profile: str = "prod"
    ignored_profiles: tuple[str, ...] = ("dev", "test")
    datasource_prefix: str = "quarkus.datasource."
    url_suffixes: tuple[str, ...] = ("jdbc.url", "url")
    kind_suffixes: tuple[str, ...] = ("db-kind", "driver", "jdbc.driver")
    schema_generation_keys: tuple[str, ...] = ("quarkus.hibernate-orm.database.generation",)
    schema_generation_inactive_values: tuple[str, ...] = ("", "none", "validate")
    sql_load_script_key: str = "quarkus.hibernate-orm.sql-load-script"
    default_sql_load_script: str = "import.sql"
    disabled_sql_load_script_values: tuple[str, ...] = ("no-file", "")
    panache: PanacheRules = Field(default_factory=PanacheRules)


class JdbcApiRules(_StrictRuleModel):
    statement_methods: tuple[str, ...] = (
        "prepareStatement",
        "prepareCall",
        "executeQuery",
        "executeUpdate",
        "execute",
    )
    receiver_type_hints: tuple[str, ...] = (
        "Connection",
        "Statement",
        "PreparedStatement",
        "CallableStatement",
        "DataSource",
    )


class ComposeDatastoreMatcherRule(_StrictRuleModel):
    kind: str
    keywords: tuple[str, ...] = ()
    database_env_keys: tuple[str, ...] = ()
    indicator_env_keys: tuple[str, ...] = ()
    default_database: str | None = None


class DockerComposeRules(_StrictRuleModel):
    file_prefixes: tuple[str, ...] = ("docker-compose",)
    datastores: tuple[ComposeDatastoreMatcherRule, ...] = (
        ComposeDatastoreMatcherRule(
            kind="postgresql",
            keywords=("postgres",),
            database_env_keys=("POSTGRES_DB", "POSTGRES_USER"),
            indicator_env_keys=("POSTGRES_DB", "POSTGRES_PASSWORD"),
            default_database="postgres",
        ),
        ComposeDatastoreMatcherRule(
            kind="db2",
            keywords=("db2",),
            database_env_keys=("DBNAME",),
            indicator_env_keys=("DBNAME",),
            default_database=None,
        ),
        ComposeDatastoreMatcherRule(
            kind="mysql",
            keywords=("mysql",),
            database_env_keys=("MYSQL_DATABASE",),
            indicator_env_keys=("MYSQL_DATABASE", "MYSQL_ROOT_PASSWORD"),
            default_database=None,
        ),
        ComposeDatastoreMatcherRule(
            kind="mariadb",
            keywords=("mariadb",),
            database_env_keys=("MARIADB_DATABASE",),
            indicator_env_keys=("MARIADB_DATABASE", "MARIADB_ROOT_PASSWORD"),
            default_database=None,
        ),
    )


class StandaloneSqlRules(_StrictRuleModel):
    dockerfile_prefixes: tuple[str, ...] = ("Dockerfile",)
    image_vendor_keywords: dict[str, str] = Field(
        default_factory=_default_standalone_image_vendor_keywords
    )
    env_database_keys: dict[str, tuple[str, ...]] = Field(
        default_factory=_default_standalone_env_database_keys
    )


class DatabaseRulesCatalog(_StrictRuleModel):
    """Validated typed configuration catalog for database extraction adapters."""

    jdbc_vendors: dict[str, JdbcVendorRule] = Field(default_factory=_default_jdbc_vendors)
    liberty: LibertyRules = Field(default_factory=LibertyRules)
    jpa: JpaRules = Field(default_factory=JpaRules)
    quarkus: QuarkusRules = Field(default_factory=QuarkusRules)
    jdbc_api: JdbcApiRules = Field(default_factory=JdbcApiRules)
    docker_compose: DockerComposeRules = Field(default_factory=DockerComposeRules)
    standalone_sql: StandaloneSqlRules = Field(default_factory=StandaloneSqlRules)


DEFAULT_DATABASE_RULES = DatabaseRulesCatalog()


def default_database_rules() -> DatabaseRulesCatalog:
    """Return the immutable in-memory default database extraction rule catalog."""
    return DEFAULT_DATABASE_RULES


# ---------------------------------------------------------------------------
# 2. Shared syntax & resolution domain value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NormalizedSourceFile:
    repo_id: str
    commit_sha: str
    path: str
    name: str
    language: str
    content: str
    file_id: str
    full_span: SourceSpan


@dataclass
class XmlElement:
    tag: str
    attrib: dict[str, str]
    start_line: int
    end_line: int
    children: list[XmlElement] = field(default_factory=list)
    _text_parts: list[str] = field(default_factory=list, repr=False)

    @property
    def text(self) -> str:
        return "".join(self._text_parts).strip()

    def find_all(self, tag: str) -> list[XmlElement]:
        matches: list[XmlElement] = []
        for child in self.children:
            if child.tag == tag:
                matches.append(child)
            matches.extend(child.find_all(tag))
        return matches

    def children_named(self, tag: str) -> list[XmlElement]:
        return [child for child in self.children if child.tag == tag]

    def child_text(self, tag: str) -> str | None:
        for child in self.children:
            if child.tag == tag and child.text:
                return child.text
        return None


@dataclass(frozen=True)
class KeyValueEntry:
    key: str
    value: str
    start_line: int
    end_line: int
    profile: str | None = None


@dataclass(frozen=True)
class EnvValue:
    value: str
    span: SourceSpan | None = None


@dataclass(frozen=True)
class ResolvedText:
    text: str
    unresolved_placeholders: tuple[str, ...]
    used_spans: tuple[SourceSpan, ...]


@dataclass(frozen=True)
class ParsedDatastoreUrl:
    status: Literal["resolved", "unsupported"]
    kind: str
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    reason: str | None = None


ParsedJdbcUrl = ParsedDatastoreUrl


@dataclass(frozen=True)
class ComposeDatastoreService:
    service_name: str
    container_name: str
    kind: str | None
    database_name: str | None
    ports: tuple[int, ...]
    environment: dict[str, str]
    span: SourceSpan


@dataclass(frozen=True)
class SqlTableRef:
    name: str
    schema_name: str | None = None


@dataclass(frozen=True)
class AnalyzedQuery:
    access_kind: Literal["read", "write", "init", "unknown"]
    operation: str
    tables: tuple[SqlTableRef, ...]
    connected_database: str | None = None


@dataclass(frozen=True)
class EntityFieldRelation:
    field_name: str
    target_type: str | None = None
    join_table: str | None = None
    join_table_span: SourceSpan | None = None


@dataclass
class JpaEntityMeta:
    class_name: str
    qualified_name: str
    entity_name: str
    explicit_table: str | None
    schema_name: str | None
    superclass_name: str | None
    inheritance_strategy: str | None
    is_panache: bool
    span: SourceSpan
    secondary_tables: list[tuple[str, SourceSpan]] = field(default_factory=list)
    join_tables: list[tuple[str, SourceSpan]] = field(default_factory=list)
    field_relations: dict[str, EntityFieldRelation] = field(default_factory=dict)


@dataclass(frozen=True)
class NamedQueryDef:
    name: str
    query: str
    is_native: bool
    result_class: str | None
    owner_class: str | None
    span: SourceSpan


@dataclass(frozen=True)
class JpqlResolution:
    access_kind: Literal["read", "write", "unknown"]
    operation: str
    entity_names: tuple[str, ...]
    extra_join_tables: tuple[str, ...]


def active_properties_map(
    entries: Iterable[KeyValueEntry],
    *,
    override_profile: str = "prod",
    ignored_profiles: Iterable[str] = ("dev", "test"),
) -> dict[str, KeyValueEntry]:
    """Select active production properties: ignore dev/test profiles; override_profile wins."""
    ignored = set(ignored_profiles)
    unprefixed: dict[str, KeyValueEntry] = {}
    overrides: dict[str, KeyValueEntry] = {}
    for entry in entries:
        if entry.profile is None:
            unprefixed[entry.key] = entry
        elif entry.profile == override_profile:
            overrides[entry.key] = entry
        elif entry.profile in ignored:
            continue
    return {**unprefixed, **overrides}


def resolve_placeholders(
    raw_value: str,
    *,
    env_map: Mapping[str, EnvValue],
    var_map: Mapping[str, EnvValue],
    allow_colon_default: bool = True,
) -> ResolvedText:
    """Resolve ${env.X}, ${X}, and ${X:default} placeholders without guessing missing values."""
    unresolved: list[str] = []
    used_spans: list[SourceSpan] = []

    def _replace(match: re.Match[str]) -> str:
        expr = match.group(1).strip()
        full_token = match.group(0)
        default_val: str | None = None
        key = expr
        if allow_colon_default and ":" in expr and not expr.startswith("env."):
            key, default_val = expr.split(":", 1)
            key = key.strip()

        if key.startswith("env."):
            env_key = key.removeprefix("env.").strip()
            found = env_map.get(env_key)
            if found is not None:
                if found.span is not None:
                    used_spans.append(found.span)
                return found.value
            if default_val is not None:
                return default_val
            unresolved.append(full_token)
            return full_token

        found = var_map.get(key) or env_map.get(key)
        if found is not None:
            if found.span is not None:
                used_spans.append(found.span)
            return found.value
        if default_val is not None:
            return default_val
        unresolved.append(full_token)
        return full_token

    resolved = PLACEHOLDER_RE.sub(_replace, raw_value)
    return ResolvedText(
        text=resolved,
        unresolved_placeholders=tuple(dict.fromkeys(unresolved)),
        used_spans=tuple(used_spans),
    )


def _parse_non_jdbc_url(
    clean: str,
    *,
    allow_non_jdbc: bool,
) -> ParsedDatastoreUrl:
    if "://" not in clean:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind="unknown",
            reason="unsupported_datasource_url",
        )
    scheme, _ = clean.split("://", 1)
    scheme_lower = scheme.lower()
    if scheme_lower not in NON_JDBC_URI_DEFAULT_PORTS:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind="unknown",
            reason="unsupported_datasource_url",
        )
    if not allow_non_jdbc:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind=scheme_lower,
            reason="unsupported_datastore_scheme",
        )
    # urlparse handles custom schemes with netloc cleanly when normalized with http://
    parsed = urlparse(clean.replace(f"{scheme}://", "http://", 1))
    host = parsed.hostname.lower() if parsed.hostname else None
    try:
        port = parsed.port or NON_JDBC_URI_DEFAULT_PORTS[scheme_lower]
    except ValueError:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind=scheme_lower,
            reason="invalid_datastore_port",
        )
    db_name = parsed.path.lstrip("/").split("/", 1)[0].strip() or None
    if scheme_lower in {"redis", "rediss"} and db_name is None:
        db_name = "0"
    if not host:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind=scheme_lower,
            host=host,
            port=port,
            database_name=db_name,
            reason="incomplete_datastore_url",
        )
    return ParsedDatastoreUrl(
        status="resolved",
        kind=scheme_lower,
        host=host,
        port=port,
        database_name=db_name,
    )


def parse_datastore_url(
    url: str,
    *,
    rules: DatabaseRulesCatalog,
    allow_non_jdbc: bool = False,
) -> ParsedDatastoreUrl:
    """Parse JDBC URLs and optional NoSQL/DB URIs against the declarative vendor catalog."""
    clean = url.strip()
    if not clean.lower().startswith(JDBC_PREFIX):
        return _parse_non_jdbc_url(clean, allow_non_jdbc=allow_non_jdbc)
    rest = clean[len(JDBC_PREFIX) :]
    if ":" not in rest:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind="unknown",
            reason="unsupported_datasource_url",
        )
    raw_vendor, sub = rest.split(":", 1)
    vendor_rule = rules.jdbc_vendors.get(raw_vendor.lower())
    if vendor_rule is None:
        return ParsedDatastoreUrl(
            status="unsupported",
            kind=raw_vendor.lower() or "unknown",
            reason="unsupported_jdbc_vendor",
        )
    vendor = vendor_rule.kind

    if sub.startswith("//"):
        parsed = urlparse(f"{vendor}:{sub}")
        host = parsed.hostname.lower() if parsed.hostname else None
        try:
            port = parsed.port or vendor_rule.default_port
        except ValueError:
            return ParsedDatastoreUrl(
                status="unsupported",
                kind=vendor,
                reason="invalid_jdbc_port",
            )
        db_segment = parsed.path.lstrip("/")
        if vendor == "db2" and ":" in db_segment:
            db_segment = db_segment.split(":", 1)[0]
        if ";" in db_segment:
            db_segment = db_segment.split(";", 1)[0]
        db_name = db_segment.strip() or None
        if not host or not db_name:
            return ParsedDatastoreUrl(
                status="unsupported",
                kind=vendor,
                host=host,
                port=port,
                database_name=db_name,
                reason="incomplete_jdbc_url",
            )
        return ParsedDatastoreUrl(
            status="resolved",
            kind=vendor,
            host=host,
            port=port,
            database_name=db_name,
        )

    if vendor_rule.embedded:
        sub_clean = sub.split(";", 1)[0].split("?", 1)[0]
        db_name = sub_clean.rsplit(":", 1)[-1].strip("/") or sub_clean
        if db_name:
            return ParsedDatastoreUrl(
                status="resolved",
                kind=vendor,
                host="embedded",
                port=None,
                database_name=db_name,
            )
    short_db = sub.split(";", 1)[0].split("?", 1)[0].split(":", 1)[0].strip("/")
    if short_db and not short_db.startswith("@"):
        return ParsedDatastoreUrl(
            status="resolved",
            kind=vendor,
            host="localhost",
            port=vendor_rule.default_port,
            database_name=short_db,
        )
    return ParsedDatastoreUrl(
        status="unsupported",
        kind=vendor,
        reason="unsupported_jdbc_url_format",
    )


def parse_jdbc_url(
    url: str,
    *,
    rules: DatabaseRulesCatalog,
) -> ParsedDatastoreUrl:
    """Backward-compatible wrapper around :func:`parse_datastore_url` for JDBC-only callers."""
    return parse_datastore_url(url, rules=rules, allow_non_jdbc=False)


# ---------------------------------------------------------------------------
# 3. Adapter -> Orchestrator canonical intermediate extraction contracts
# ---------------------------------------------------------------------------


@dataclass
class CandidateDatastoreBinding:
    """Framework-agnostic datastore binding candidate emitted by a DatabaseBindingAdapter."""

    repo_id: str
    binding_name: str
    datastore_key: str
    kind: str
    host: str | None
    port: int | None
    database_name: str | None
    canonical_database_name: str | None
    container_name: str | None
    resolution_status: DatastoreResolutionStatus
    resolution_reason: str | None
    jndi_name: str | None
    persistence_unit: str | None
    raw_locator: str | None
    unresolved_placeholders: list[str]
    file_ids: set[str]
    spans: list[SourceSpan]
    listed_classes: set[str] = field(default_factory=set)
    exclude_unlisted_classes: bool = False
    schema_gen_spans: list[SourceSpan] = field(default_factory=list)
    seed_script_names: dict[str, SourceSpan] = field(default_factory=dict)
    standalone_fallback: bool = False


@dataclass(frozen=True)
class ExtractedTableMapping:
    """Framework-agnostic entity/document -> table/collection declaration."""

    table_name: str
    schema_name: str | None
    naming_source: TableNamingSource
    entity_name: str
    alias_entity_names: tuple[str, ...]
    operation: str
    source_span: SourceSpan
    extra_spans: tuple[SourceSpan, ...] = ()
    persistence_unit_hint: str | None = None
    enclosing_class: str | None = None
    enclosing_class_span: SourceSpan | None = None
    is_primary_entity_table: bool = True


@dataclass(frozen=True)
class ExtractedAccessOperation:
    """Framework-agnostic database operation emitted by a DatabaseAccessAdapter."""

    access_kind: DatabaseAccessKind
    operation: str
    source_span: SourceSpan
    extra_spans: tuple[SourceSpan, ...] = ()
    table_name: str | None = None
    schema_name: str | None = None
    naming_source: TableNamingSource = "sql"
    target_entity: str | None = None
    query_name: str | None = None
    persistence_unit_hint: str | None = None
    file_id: str | None = None
    seed_script_path: str | None = None
    enclosing_class: str | None = None
    enclosing_class_span: SourceSpan | None = None
    enclosing_method: str | None = None
    enclosing_method_span: SourceSpan | None = None


@dataclass
class ComponentAccessOutput:
    """Combined table mappings and access operations returned by a DatabaseAccessAdapter."""

    mappings: list[ExtractedTableMapping] = field(default_factory=list)
    operations: list[ExtractedAccessOperation] = field(default_factory=list)


def make_datastore_key(
    *,
    status: DatastoreResolutionStatus,
    kind: str,
    host: str | None,
    canonical_database_name: str | None,
    repo_id: str,
    binding_name: str,
) -> str:
    """Build the canonical datastore key for resolved or non-resolved bindings."""
    if status == "resolved":
        resolved_host = (host or "unspecified").strip().lower()
        resolved_db = (canonical_database_name or "").strip().lower()
        return f"{kind}:{resolved_host}:{resolved_db}"
    return f"{status}:{repo_id}:{binding_name}"


def make_candidate_binding(
    *,
    repo_id: str,
    binding_name: str,
    kind: str,
    resolution_status: DatastoreResolutionStatus,
    host: str | None = None,
    port: int | None = None,
    database_name: str | None = None,
    canonical_database_name: str | None = None,
    container_name: str | None = None,
    resolution_reason: str | None = None,
    jndi_name: str | None = None,
    persistence_unit: str | None = None,
    raw_locator: str | None = None,
    unresolved_placeholders: list[str] | None = None,
    file_ids: set[str] | None = None,
    spans: list[SourceSpan] | None = None,
    listed_classes: set[str] | None = None,
    exclude_unlisted_classes: bool = False,
    schema_gen_spans: list[SourceSpan] | None = None,
    seed_script_names: dict[str, SourceSpan] | None = None,
    standalone_fallback: bool = False,
    datastore_key: str | None = None,
) -> CandidateDatastoreBinding:
    """Construct a CandidateDatastoreBinding with consistent canonical DB name and key."""
    canon_db = (
        canonical_database_name
        if canonical_database_name is not None
        else (database_name.strip().lower() if database_name else None)
    )
    ds_key = (
        datastore_key
        if datastore_key is not None
        else make_datastore_key(
            status=resolution_status,
            kind=kind,
            host=host,
            canonical_database_name=canon_db,
            repo_id=repo_id,
            binding_name=binding_name,
        )
    )
    return CandidateDatastoreBinding(
        repo_id=repo_id,
        binding_name=binding_name,
        datastore_key=ds_key,
        kind=kind,
        host=host,
        port=port,
        database_name=database_name,
        canonical_database_name=canon_db,
        container_name=container_name,
        resolution_status=resolution_status,
        resolution_reason=resolution_reason,
        jndi_name=jndi_name,
        persistence_unit=persistence_unit,
        raw_locator=raw_locator,
        unresolved_placeholders=list(unresolved_placeholders or ()),
        file_ids=set(file_ids or ()),
        spans=list(spans or ()),
        listed_classes=set(listed_classes or ()),
        exclude_unlisted_classes=exclude_unlisted_classes,
        schema_gen_spans=list(schema_gen_spans or ()),
        seed_script_names=dict(seed_script_names or {}),
        standalone_fallback=standalone_fallback,
    )


def build_access_operation(
    *,
    access_kind: DatabaseAccessKind,
    operation: str,
    source_span: SourceSpan,
    extra_spans: tuple[SourceSpan, ...] = (),
    table_name: str | None = None,
    schema_name: str | None = None,
    naming_source: TableNamingSource = "sql",
    target_entity: str | None = None,
    query_name: str | None = None,
    persistence_unit_hint: str | None = None,
    file_id: str | None = None,
    seed_script_path: str | None = None,
    enclosing_class: str | None = None,
    enclosing_class_span: SourceSpan | None = None,
    enclosing_method: str | None = None,
    enclosing_method_span: SourceSpan | None = None,
    enclosing_context: Mapping[str, Any] | None = None,
) -> ExtractedAccessOperation:
    """Construct an ExtractedAccessOperation, optionally applying shared enclosing/PU context."""
    if enclosing_context:
        if persistence_unit_hint is None:
            persistence_unit_hint = enclosing_context.get("persistence_unit_hint")
        if enclosing_class is None:
            enclosing_class = enclosing_context.get("enclosing_class")
        if enclosing_class_span is None:
            enclosing_class_span = enclosing_context.get("enclosing_class_span")
        if enclosing_method is None:
            enclosing_method = enclosing_context.get("enclosing_method")
        if enclosing_method_span is None:
            enclosing_method_span = enclosing_context.get("enclosing_method_span")
    return ExtractedAccessOperation(
        access_kind=access_kind,
        operation=operation,
        source_span=source_span,
        extra_spans=extra_spans,
        table_name=table_name,
        schema_name=schema_name,
        naming_source=naming_source,
        target_entity=target_entity,
        query_name=query_name,
        persistence_unit_hint=persistence_unit_hint,
        file_id=file_id,
        seed_script_path=seed_script_path,
        enclosing_class=enclosing_class,
        enclosing_class_span=enclosing_class_span,
        enclosing_method=enclosing_method,
        enclosing_method_span=enclosing_method_span,
    )


@dataclass
class ComponentExtractionCache:
    """Typed per-component extraction cache shared across database adapters."""

    parsed_sql_by_path: dict[str, list[tuple[AnalyzedQuery, SourceSpan]]] | None = None
    jpa_persistence_units: list[Any] | None = None
    jpa_mapping_files: list[str] = field(default_factory=list)
    java_component_index: Any = None


@dataclass
class ComponentBindingInput:
    """Inputs supplied to each DatabaseBindingAdapter for a single component repository."""

    snapshot_id: str
    repo_id: str
    files: list[NormalizedSourceFile]
    env_map: dict[str, EnvValue]
    bootstrap_vars: dict[str, EnvValue]
    rules: DatabaseRulesCatalog
    cache: ComponentExtractionCache = field(default_factory=ComponentExtractionCache)
    module_root: str = ""


@dataclass
class ComponentAccessInput:
    """Inputs supplied to each DatabaseAccessAdapter for a single component repository."""

    snapshot_id: str
    repo_id: str
    files: list[NormalizedSourceFile]
    bindings: list[CandidateDatastoreBinding]
    rules: DatabaseRulesCatalog
    cache: ComponentExtractionCache = field(default_factory=ComponentExtractionCache)
    module_root: str = ""
