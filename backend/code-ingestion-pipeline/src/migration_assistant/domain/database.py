"""Domain models, declarative YAML rule catalog, and helpers for database extraction (#183)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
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
DEFAULT_RULES_PATH = Path(__file__).resolve().parents[3] / "config" / "database-rules.yaml"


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
# 1. Declarative YAML rules catalog models
# ---------------------------------------------------------------------------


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
    vendor_keywords: dict[str, str] = Field(default_factory=dict)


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
    secondary_tables: str = "SecondaryTables"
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
    datastores: tuple[ComposeDatastoreMatcherRule, ...] = ()


class StandaloneSqlRules(_StrictRuleModel):
    dockerfile_prefixes: tuple[str, ...] = ("Dockerfile",)
    image_vendor_keywords: dict[str, str] = Field(default_factory=dict)
    env_database_keys: dict[str, tuple[str, ...]] = Field(default_factory=dict)


class DatabaseRulesCatalog(_StrictRuleModel):
    """Validated declarative configuration catalog for database extraction adapters."""

    jdbc_vendors: dict[str, JdbcVendorRule] = Field(default_factory=dict)
    liberty: LibertyRules = Field(default_factory=LibertyRules)
    jpa: JpaRules = Field(default_factory=JpaRules)
    quarkus: QuarkusRules = Field(default_factory=QuarkusRules)
    jdbc_api: JdbcApiRules = Field(default_factory=JdbcApiRules)
    docker_compose: DockerComposeRules = Field(default_factory=DockerComposeRules)
    standalone_sql: StandaloneSqlRules = Field(default_factory=StandaloneSqlRules)


@cache
def _cached_rules(resolved_path: Path) -> DatabaseRulesCatalog:
    raw = yaml.safe_load(resolved_path.read_text(encoding="utf-8")) or {}
    return DatabaseRulesCatalog.model_validate(raw)


def _resolve_default_rules_path() -> Path | None:
    candidates = (
        DEFAULT_RULES_PATH,
        Path.cwd() / "code-ingestion-pipeline" / "config" / "database-rules.yaml",
        Path.cwd() / "config" / "database-rules.yaml",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def load_database_rules(path: Path | None = None) -> DatabaseRulesCatalog:
    """Load and validate the declarative database extraction rule catalog."""
    if path is not None:
        return _cached_rules(path.resolve())
    resolved = _resolve_default_rules_path()
    if resolved is not None:
        return _cached_rules(resolved)
    return DatabaseRulesCatalog()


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
class ParsedJdbcUrl:
    status: Literal["resolved", "unsupported"]
    kind: str
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    reason: str | None = None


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


def parse_jdbc_url(
    url: str,
    *,
    rules: DatabaseRulesCatalog | None = None,
) -> ParsedJdbcUrl:
    """Parse standard JDBC URLs against the declarative vendor catalog."""
    catalog = rules or load_database_rules()
    clean = url.strip()
    if not clean.lower().startswith(JDBC_PREFIX):
        return ParsedJdbcUrl(
            status="unsupported",
            kind="unknown",
            reason="unsupported_datasource_url",
        )
    rest = clean[len(JDBC_PREFIX) :]
    if ":" not in rest:
        return ParsedJdbcUrl(
            status="unsupported",
            kind="unknown",
            reason="unsupported_datasource_url",
        )
    raw_vendor, sub = rest.split(":", 1)
    vendor_rule = catalog.jdbc_vendors.get(raw_vendor.lower())
    if vendor_rule is None:
        return ParsedJdbcUrl(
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
            return ParsedJdbcUrl(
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
            return ParsedJdbcUrl(
                status="unsupported",
                kind=vendor,
                host=host,
                port=port,
                database_name=db_name,
                reason="incomplete_jdbc_url",
            )
        return ParsedJdbcUrl(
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
            return ParsedJdbcUrl(
                status="resolved",
                kind=vendor,
                host="embedded",
                port=None,
                database_name=db_name,
            )
    short_db = sub.split(";", 1)[0].split("?", 1)[0].split(":", 1)[0].strip("/")
    if short_db and not short_db.startswith("@"):
        return ParsedJdbcUrl(
            status="resolved",
            kind=vendor,
            host="localhost",
            port=vendor_rule.default_port,
            database_name=short_db,
        )
    return ParsedJdbcUrl(
        status="unsupported",
        kind=vendor,
        reason="unsupported_jdbc_url_format",
    )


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


@dataclass
class ComponentBindingInput:
    """Inputs supplied to each DatabaseBindingAdapter for a single component repository."""

    snapshot_id: str
    repo_id: str
    files: list[NormalizedSourceFile]
    env_map: dict[str, EnvValue]
    bootstrap_vars: dict[str, EnvValue]
    rules: DatabaseRulesCatalog
    shared_cache: dict[str, Any] = field(default_factory=dict)


@dataclass
class ComponentAccessInput:
    """Inputs supplied to each DatabaseAccessAdapter for a single component repository."""

    snapshot_id: str
    repo_id: str
    files: list[NormalizedSourceFile]
    bindings: list[CandidateDatastoreBinding]
    rules: DatabaseRulesCatalog
    shared_cache: dict[str, Any] = field(default_factory=dict)
