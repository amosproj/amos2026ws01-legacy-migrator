"""Deterministic parsers for database configs, SQL/JPQL queries, and Java persistence ASTs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal
from urllib.parse import urlparse
from xml.parsers import expat

import tree_sitter_java
import yaml
import yaml.resolver
from tree_sitter import Language, Node, Parser

from app.graph_schema.models import normalize_path
from shared_contracts.source_span import SourceSpan

PLACEHOLDER_RE = re.compile(r"\$\{([^}]+)\}")
JDBC_PREFIX = "jdbc:"
SUPPORTED_JDBC_VENDORS: dict[str, str] = {
    "postgresql": "postgresql",
    "postgres": "postgresql",
    "db2": "db2",
    "mysql": "mysql",
    "mariadb": "mariadb",
    "h2": "h2",
    "derby": "derby",
    "sqlserver": "sqlserver",
    "oracle": "oracle",
    "sqlite": "sqlite",
}
DEFAULT_PORTS: dict[str, int] = {
    "postgresql": 5432,
    "db2": 50000,
    "mysql": 3306,
    "mariadb": 3306,
    "sqlserver": 1433,
    "oracle": 1521,
}

SQL_KEYWORDS = frozenset(
    {
        "AS",
        "ON",
        "USING",
        "WHERE",
        "GROUP",
        "ORDER",
        "HAVING",
        "LIMIT",
        "OFFSET",
        "FETCH",
        "FOR",
        "UNION",
        "INTERSECT",
        "EXCEPT",
        "INNER",
        "LEFT",
        "RIGHT",
        "FULL",
        "CROSS",
        "OUTER",
        "NATURAL",
        "JOIN",
        "SET",
        "VALUES",
        "INTO",
        "FROM",
        "SELECT",
        "DISTINCT",
        "ONLY",
        "LATERAL",
        "WITH",
        "UR",
        "CS",
        "RS",
        "RR",
    }
)

PANACHE_BASE_TYPES = frozenset(
    {"PanacheEntity", "PanacheEntityBase", "PanacheRepository", "PanacheRepositoryBase"}
)
PANACHE_READ_METHODS = frozenset(
    {
        "findById",
        "findByIdOptional",
        "find",
        "list",
        "listAll",
        "stream",
        "streamAll",
        "count",
    }
)
PANACHE_WRITE_METHODS = frozenset(
    {
        "persist",
        "persistAndFlush",
        "delete",
        "deleteAll",
        "deleteById",
        "update",
    }
)


def make_span(
    repo_id: str, commit_sha: str, path: str, start_line: int, end_line: int
) -> SourceSpan:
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
# 1. Comment-safe, line-tracking XML parser (persistence.xml, orm.xml, server.xml)
# ---------------------------------------------------------------------------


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


def _local_xml_name(raw_name: str) -> str:
    if "}" in raw_name:
        raw_name = raw_name.rsplit("}", 1)[-1]
    if ":" in raw_name:
        raw_name = raw_name.rsplit(":", 1)[-1]
    return raw_name


def parse_xml_elements(content: str) -> XmlElement | None:
    """Parse XML ignoring <!-- ... --> comments while preserving exact 1-based line spans."""
    parser = expat.ParserCreate(namespace_separator="}")
    stack: list[XmlElement] = []
    root: list[XmlElement] = []

    def start_element(name: str, attrs: dict[str, str]) -> None:
        clean_attrs = {_local_xml_name(k): v for k, v in attrs.items()}
        elem = XmlElement(
            tag=_local_xml_name(name),
            attrib=clean_attrs,
            start_line=parser.CurrentLineNumber,
            end_line=parser.CurrentLineNumber,
        )
        if stack:
            stack[-1].children.append(elem)
        else:
            root.append(elem)
        stack.append(elem)

    def end_element(_name: str) -> None:
        if stack:
            elem = stack.pop()
            elem.end_line = max(elem.start_line, parser.CurrentLineNumber)

    def char_data(data: str) -> None:
        if stack:
            stack[-1]._text_parts.append(data)

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = char_data
    try:
        parser.Parse(content.lstrip("\ufeff"), True)
    except expat.ExpatError:
        return None
    return root[0] if root else None


# ---------------------------------------------------------------------------
# 2. Properties & .env parser (application.properties, server.env, bootstrap.properties)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyValueEntry:
    key: str
    value: str
    start_line: int
    end_line: int
    profile: str | None = None


def _split_property_key_value(line: str) -> tuple[str, str] | None:
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch in ("=", ":"):
            return line[:idx].strip(), line[idx + 1 :].strip()
        if ch in (" ", "\t"):
            rest = line[idx + 1 :].lstrip()
            if rest.startswith(("=", ":")):
                return line[:idx].strip(), rest[1:].strip()
            return line[:idx].strip(), rest
    return None


def parse_key_value_file(content: str, *, is_env_file: bool = False) -> list[KeyValueEntry]:
    """Parse .properties or .env lines, ignoring #/! comments and tracking line ranges."""
    raw_lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    entries: list[KeyValueEntry] = []
    idx = 0
    total = len(raw_lines)
    while idx < total:
        raw = raw_lines[idx]
        stripped = raw.strip()
        line_no = idx + 1
        idx += 1
        if (
            not stripped
            or stripped.startswith("#")
            or (not is_env_file and stripped.startswith("!"))
        ):
            continue

        logical = stripped
        end_line = line_no
        if not is_env_file:
            while logical.endswith("\\") and not logical.endswith("\\\\") and idx < total:
                logical = logical[:-1] + raw_lines[idx].strip()
                end_line = idx + 1
                idx += 1

        if is_env_file and logical.startswith("export "):
            logical = logical.removeprefix("export ").strip()

        if is_env_file:
            if "=" not in logical:
                continue
            key, val = logical.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                entries.append(
                    KeyValueEntry(key=key, value=val, start_line=line_no, end_line=end_line)
                )
            continue

        parsed = _split_property_key_value(logical)
        if parsed is None:
            continue
        key, val = parsed
        if not key:
            continue
        profile: str | None = None
        if key.startswith("%") and "." in key:
            prof_part, remainder = key[1:].split(".", 1)
            if prof_part and remainder:
                profile = prof_part
                key = remainder
        entries.append(
            KeyValueEntry(
                key=key,
                value=val,
                start_line=line_no,
                end_line=end_line,
                profile=profile,
            )
        )
    return entries


def active_properties_map(entries: list[KeyValueEntry]) -> dict[str, KeyValueEntry]:
    """Select active production properties: ignore %dev/%test; %prod overrides unprefixed."""
    unprefixed: dict[str, KeyValueEntry] = {}
    prod_overrides: dict[str, KeyValueEntry] = {}
    for entry in entries:
        if entry.profile is None:
            unprefixed[entry.key] = entry
        elif entry.profile == "prod":
            prod_overrides[entry.key] = entry
    return {**unprefixed, **prod_overrides}


# ---------------------------------------------------------------------------
# 3. Placeholder & JDBC URL resolution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EnvValue:
    value: str
    span: SourceSpan | None = None


@dataclass(frozen=True)
class ResolvedText:
    text: str
    unresolved_placeholders: tuple[str, ...]
    used_spans: tuple[SourceSpan, ...]


def resolve_placeholders(
    raw_value: str,
    *,
    env_map: dict[str, EnvValue],
    var_map: dict[str, EnvValue],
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


@dataclass(frozen=True)
class ParsedJdbcUrl:
    status: Literal["resolved", "unsupported"]
    kind: str
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    reason: str | None = None


def parse_jdbc_url(url: str) -> ParsedJdbcUrl:
    """Parse standard JDBC URLs for PostgreSQL, Db2, and common relational drivers."""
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
    vendor = SUPPORTED_JDBC_VENDORS.get(raw_vendor.lower())
    if vendor is None:
        return ParsedJdbcUrl(
            status="unsupported",
            kind=raw_vendor.lower() or "unknown",
            reason="unsupported_jdbc_vendor",
        )

    if sub.startswith("//"):
        # Handle Db2 trailing `:param=val;` on database path segment.
        parsed = urlparse(f"{vendor}:{sub}")
        host = parsed.hostname.lower() if parsed.hostname else None
        try:
            port = parsed.port or DEFAULT_PORTS.get(vendor)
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

    # Embedded or local shorthand such as jdbc:postgresql:db, jdbc:db2:ORDERDB, jdbc:h2:mem:test
    if vendor in ("h2", "derby", "sqlite"):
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
            port=DEFAULT_PORTS.get(vendor),
            database_name=short_db,
        )
    return ParsedJdbcUrl(
        status="unsupported",
        kind=vendor,
        reason="unsupported_jdbc_url_format",
    )


# ---------------------------------------------------------------------------
# 4. Docker Compose datastore container parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ComposeDatastoreService:
    service_name: str
    container_name: str
    kind: str | None
    database_name: str | None
    ports: tuple[int, ...]
    environment: dict[str, str]
    span: SourceSpan


class _LineLoader(yaml.SafeLoader):
    pass


def _construct_mapping_with_lines(loader: _LineLoader, node: yaml.MappingNode) -> dict[str, Any]:
    mapping: dict[str, Any] = {}
    lines: dict[str, tuple[int, int]] = {}
    for key_node, val_node in node.value:
        key = loader.construct_object(key_node)
        val = loader.construct_object(val_node)
        if isinstance(key, str):
            mapping[key] = val
            start = key_node.start_mark.line + 1
            end = max(start, val_node.end_mark.line + (1 if val_node.end_mark.column > 0 else 0))
            lines[key] = (start, end)
    mapping["__lines__"] = lines
    return mapping


_LineLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_with_lines,
)


def parse_compose_datastores(
    content: str, *, repo_id: str, commit_sha: str, path: str
) -> list[ComposeDatastoreService]:
    """Extract service/container definitions and DB env hints from a docker-compose YAML file."""
    try:
        loaded = yaml.load(content, Loader=_LineLoader)
    except yaml.YAMLError:
        return []
    if not isinstance(loaded, dict):
        return []
    services = loaded.get("services")
    if not isinstance(services, dict):
        return []
    service_lines: dict[str, tuple[int, int]] = services.get("__lines__", {})
    results: list[ComposeDatastoreService] = []
    for svc_name, svc_body in services.items():
        if svc_name == "__lines__" or not isinstance(svc_body, dict):
            continue
        container = str(svc_body.get("container_name") or svc_name).strip()
        image = str(svc_body.get("image") or "").lower()
        raw_env = svc_body.get("environment")
        env_dict: dict[str, str] = {}
        if isinstance(raw_env, dict):
            env_dict = {
                str(k): str(v) for k, v in raw_env.items() if k != "__lines__" and v is not None
            }
        elif isinstance(raw_env, list):
            for item in raw_env:
                if isinstance(item, str) and "=" in item:
                    k, v = item.split("=", 1)
                    env_dict[k.strip()] = v.strip()

        ports: list[int] = []
        raw_ports = svc_body.get("ports")
        if isinstance(raw_ports, list):
            for p in raw_ports:
                p_str = str(p).split("/", 1)[0]
                last_part = p_str.rsplit(":", 1)[-1]
                if last_part.isdigit():
                    ports.append(int(last_part))

        kind: str | None = None
        db_name: str | None = None
        lower_check = f"{svc_name.lower()} {container.lower()} {image}"
        if (
            "postgres" in lower_check
            or "POSTGRES_DB" in env_dict
            or "POSTGRES_PASSWORD" in env_dict
        ):
            kind = "postgresql"
            db_name = env_dict.get("POSTGRES_DB") or env_dict.get("POSTGRES_USER") or "postgres"
        elif "db2" in lower_check or "DBNAME" in env_dict:
            kind = "db2"
            db_name = env_dict.get("DBNAME")
        elif "mysql" in lower_check or "MYSQL_DATABASE" in env_dict:
            kind = "mysql"
            db_name = env_dict.get("MYSQL_DATABASE")
        elif "mariadb" in lower_check or "MARIADB_DATABASE" in env_dict:
            kind = "mariadb"
            db_name = env_dict.get("MARIADB_DATABASE")

        start_line, end_line = service_lines.get(svc_name, (1, 1))
        results.append(
            ComposeDatastoreService(
                service_name=svc_name,
                container_name=container,
                kind=kind,
                database_name=db_name,
                ports=tuple(ports),
                environment=env_dict,
                span=make_span(repo_id, commit_sha, path, start_line, end_line),
            )
        )
    return results


# ---------------------------------------------------------------------------
# 5. Comment-safe SQL & JPQL query / DDL analyzers
# ---------------------------------------------------------------------------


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


def strip_sql_comments_preserving_lines(sql: str) -> str:
    """Replace SQL -- and /* ... */ comments with spaces while keeping newlines intact."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if in_single:
            out.append(ch)
            if ch == "'" and nxt == "'":
                out.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            out.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.extend((" ", " "))
            i += 2
            while i < n and not (sql[i] == "*" and i + 1 < n and sql[i + 1] == "/"):
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            if i < n:
                out.extend((" ", " "))
                i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_sql_statements_with_lines(content: str) -> list[tuple[str, int, int]]:
    """Split comment-stripped SQL script on semicolons outside quotes with 1-based line ranges."""
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = strip_sql_comments_preserving_lines(normalized)
    statements: list[tuple[str, int, int]] = []
    buf: list[str] = []
    line = 1
    stmt_start: int | None = None
    stmt_end = 1
    in_single = False
    in_double = False
    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        if ch == "\n":
            buf.append(ch)
            line += 1
            i += 1
            continue
        if in_single:
            buf.append(ch)
            stmt_end = line
            if ch == "'" and i + 1 < n and cleaned[i + 1] == "'":
                buf.append("'")
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(ch)
            stmt_end = line
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == ";":
            text = "".join(buf).strip()
            if text and stmt_start is not None:
                statements.append((text, stmt_start, max(stmt_start, stmt_end)))
            buf.clear()
            stmt_start = None
            i += 1
            continue
        if not ch.isspace():
            if stmt_start is None:
                stmt_start = line
            stmt_end = line
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        buf.append(ch)
        i += 1

    trailing = "".join(buf).strip()
    if trailing and stmt_start is not None:
        statements.append((trailing, stmt_start, max(stmt_start, stmt_end)))
    return statements


def _clean_ident(raw: str) -> str:
    token = raw.strip().strip(",").strip()
    if len(token) >= 2 and (
        (token[0] == '"' and token[-1] == '"')
        or (token[0] == "`" and token[-1] == "`")
        or (token[0] == "[" and token[-1] == "]")
    ):
        return token[1:-1].strip()
    return token


def _parse_qualified_table(raw: str) -> SqlTableRef | None:
    token = raw.strip().rstrip(",;(")
    if not token or token.startswith("(") or token.startswith(":"):
        return None
    if "." in token:
        schema_part, table_part = token.rsplit(".", 1)
        schema_clean = _clean_ident(schema_part)
        table_clean = _clean_ident(table_part)
    else:
        schema_clean = None
        table_clean = _clean_ident(token)
    if not table_clean or table_clean.upper() in SQL_KEYWORDS:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$#]*", table_clean):
        return None
    return SqlTableRef(name=table_clean, schema_name=schema_clean or None)


_SQL_TOKEN_RE = re.compile(
    r"""'[^']*(?:''[^']*)*'|"[^"]+"|`[^`]+`|\[[^\]]+\]|[(),;]|[A-Za-z_][A-Za-z0-9_.$#]*|\S"""
)


def _extract_select_from_tables(tokens: list[str]) -> list[SqlTableRef]:
    """Extract table references from FROM and JOIN clauses (including comma-separated lists)."""
    tables: list[SqlTableRef] = []
    depth = 0
    in_from_list_at_depth: set[int] = set()
    expecting_table = False
    after_table = False

    idx = 0
    total = len(tokens)
    while idx < total:
        tok = tokens[idx]
        upper = tok.upper()
        if tok == "(":
            depth += 1
            expecting_table = False
            after_table = False
            idx += 1
            continue
        if tok == ")":
            in_from_list_at_depth.discard(depth)
            depth = max(0, depth - 1)
            expecting_table = False
            after_table = True
            idx += 1
            continue

        if upper == "FROM":
            in_from_list_at_depth.add(depth)
            expecting_table = True
            after_table = False
            idx += 1
            continue

        if upper == "JOIN":
            expecting_table = True
            after_table = False
            idx += 1
            continue

        if upper in {
            "WHERE",
            "GROUP",
            "ORDER",
            "HAVING",
            "LIMIT",
            "OFFSET",
            "FETCH",
            "UNION",
            "INTERSECT",
            "EXCEPT",
            "WINDOW",
            "FOR",
        }:
            in_from_list_at_depth.discard(depth)
            expecting_table = False
            after_table = False
            idx += 1
            continue

        if tok == "," and depth in in_from_list_at_depth:
            expecting_table = True
            after_table = False
            idx += 1
            continue

        if upper == "ON" or upper == "USING":
            expecting_table = False
            after_table = False
            idx += 1
            continue

        if expecting_table:
            if upper in {"ONLY", "LATERAL"}:
                idx += 1
                continue
            ref = _parse_qualified_table(tok)
            if ref is not None:
                tables.append(ref)
            expecting_table = False
            after_table = True
            idx += 1
            continue

        if after_table and upper == "AS":
            idx += 2
            after_table = False
            continue

        after_table = False
        idx += 1

    deduped: list[SqlTableRef] = []
    seen: set[tuple[str | None, str]] = set()
    for ref in tables:
        key = ((ref.schema_name or "").lower() or None, ref.name.lower())
        if key not in seen:
            seen.add(key)
            deduped.append(ref)
    return deduped


def analyze_sql_statement(sql: str, *, is_script_file: bool = False) -> AnalyzedQuery | None:
    """Classify one SQL statement into read/write/init/unknown and extract referenced tables."""
    cleaned = strip_sql_comments_preserving_lines(sql).strip().rstrip(";").strip()
    if not cleaned:
        return None
    tokens = _SQL_TOKEN_RE.findall(cleaned)
    if not tokens:
        return None

    head = tokens[0].upper()
    second = tokens[1].upper() if len(tokens) > 1 else ""

    # Db2 CONNECT TO <dbname> / USE <dbname>
    if head == "CONNECT" and second == "TO" and len(tokens) >= 3:
        db = _clean_ident(tokens[2])
        return AnalyzedQuery(
            access_kind="init",
            operation="sql_connect",
            tables=(),
            connected_database=db or None,
        )
    if head == "CREATE" and second in {"DATABASE", "DB"} and len(tokens) >= 3:
        db = _clean_ident(tokens[2])
        return AnalyzedQuery(
            access_kind="init",
            operation="sql_ddl",
            tables=(),
            connected_database=db or None,
        )

    # DDL: CREATE/ALTER/DROP/TRUNCATE TABLE and CREATE [UNIQUE] INDEX ... ON <table>
    if head in {"CREATE", "ALTER", "DROP", "TRUNCATE"}:
        if second == "TABLE" or (head == "TRUNCATE" and second != "TABLE"):
            pos = 2 if second == "TABLE" else 1
            while pos < len(tokens) and tokens[pos].upper() in {"IF", "NOT", "EXISTS", "ONLY"}:
                pos += 1
            ref = _parse_qualified_table(tokens[pos]) if pos < len(tokens) else None
            return AnalyzedQuery(
                access_kind="init",
                operation="sql_ddl",
                tables=(ref,) if ref else (),
            )
        if head == "CREATE" and ("INDEX" in (second, tokens[2].upper() if len(tokens) > 2 else "")):
            for idx, tok in enumerate(tokens):
                if tok.upper() == "ON" and idx + 1 < len(tokens):
                    ref = _parse_qualified_table(tokens[idx + 1])
                    return AnalyzedQuery(
                        access_kind="init",
                        operation="sql_ddl",
                        tables=(ref,) if ref else (),
                    )
        # Other DDL statements (CREATE SEQUENCE, CREATE SCHEMA, GRANT, SET, etc.)
        return AnalyzedQuery(access_kind="init", operation="sql_ddl", tables=())

    if head in {"SET", "COMMIT", "ROLLBACK", "TERMINATE", "GRANT", "REVOKE", "ECHO"}:
        return None

    # INSERT INTO <table>
    if head == "INSERT":
        pos = 2 if second == "INTO" else 1
        ref = _parse_qualified_table(tokens[pos]) if pos < len(tokens) else None
        if ref is None:
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
        return AnalyzedQuery(
            access_kind="init" if is_script_file else "write",
            operation="sql_seed" if is_script_file else "sql_insert",
            tables=(ref,),
        )

    # UPDATE <table> SET ...
    if head == "UPDATE":
        pos = 2 if second == "ONLY" else 1
        ref = _parse_qualified_table(tokens[pos]) if pos < len(tokens) else None
        if ref is None:
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
        return AnalyzedQuery(
            access_kind="init" if is_script_file else "write",
            operation="sql_seed" if is_script_file else "sql_update",
            tables=(ref,),
        )

    # DELETE FROM <table> ...
    if head == "DELETE":
        pos = 2 if second == "FROM" else 1
        if pos < len(tokens) and tokens[pos].upper() == "ONLY":
            pos += 1
        ref = _parse_qualified_table(tokens[pos]) if pos < len(tokens) else None
        if ref is None:
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
        return AnalyzedQuery(
            access_kind="init" if is_script_file else "write",
            operation="sql_seed" if is_script_file else "sql_delete",
            tables=(ref,),
        )

    # MERGE INTO <table> ...
    if head == "MERGE":
        pos = 2 if second == "INTO" else 1
        ref = _parse_qualified_table(tokens[pos]) if pos < len(tokens) else None
        if ref is None:
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
        return AnalyzedQuery(
            access_kind="init" if is_script_file else "write",
            operation="sql_seed" if is_script_file else "sql_merge",
            tables=(ref,),
        )

    # SELECT / WITH ... SELECT / VALUES
    if head == "VALUES":
        return None
    if head in {"SELECT", "WITH"}:
        has_from = any(tok.upper() == "FROM" for tok in tokens)
        if not has_from:
            # Table-less scalar check such as `SELECT 1` or `SELECT 'ä'`.
            return None
        tables = _extract_select_from_tables(tokens)
        if not tables:
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
        return AnalyzedQuery(
            access_kind="read",
            operation="sql_select",
            tables=tuple(tables),
        )

    return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())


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
class JpqlResolution:
    access_kind: Literal["read", "write", "unknown"]
    operation: str
    entity_names: tuple[str, ...]
    extra_join_tables: tuple[str, ...]


def analyze_jpql_statement(
    jpql: str,
    entities_by_name: dict[str, JpaEntityMeta],
) -> JpqlResolution:
    """Resolve JPQL SELECT/FROM/UPDATE/DELETE against JPA entities and @JoinTable relations."""
    cleaned = strip_sql_comments_preserving_lines(jpql).strip().rstrip(";").strip()
    if not cleaned:
        return JpqlResolution("unknown", "unresolved_jpql", (), ())
    tokens = _SQL_TOKEN_RE.findall(cleaned)
    if not tokens:
        return JpqlResolution("unknown", "unresolved_jpql", (), ())

    def _lookup_entity(token: str) -> JpaEntityMeta | None:
        simple = token.rsplit(".", 1)[-1]
        return entities_by_name.get(token) or entities_by_name.get(simple)

    head = tokens[0].upper()
    second = tokens[1].upper() if len(tokens) > 1 else ""

    if head == "UPDATE" and len(tokens) >= 2:
        ent = _lookup_entity(tokens[1])
        if ent is None:
            return JpqlResolution("unknown", "unresolved_jpql", (), ())
        return JpqlResolution("write", "jpql_update", (ent.class_name,), ())

    if head == "DELETE":
        pos = 2 if second == "FROM" else 1
        ent = _lookup_entity(tokens[pos]) if pos < len(tokens) else None
        if ent is None:
            return JpqlResolution("unknown", "unresolved_jpql", (), ())
        return JpqlResolution("write", "jpql_delete", (ent.class_name,), ())

    if head not in {"SELECT", "FROM"}:
        return JpqlResolution("unknown", "unresolved_jpql", (), ())

    matched_entities: list[str] = []
    extra_join_tables: list[str] = []
    alias_to_entity: dict[str, JpaEntityMeta] = {}

    def _record_entity(ent: JpaEntityMeta, alias: str | None) -> None:
        if ent.class_name not in matched_entities:
            matched_entities.append(ent.class_name)
        if alias and alias.upper() not in SQL_KEYWORDS:
            alias_to_entity[alias] = ent

    def _resolve_path_expr(path_tok: str, alias: str | None) -> bool:
        if "." not in path_tok:
            return False
        parts = path_tok.split(".")
        cur_ent = alias_to_entity.get(parts[0])
        if cur_ent is None:
            return False
        resolved_any = False
        for seg in parts[1:]:
            rel = cur_ent.field_relations.get(seg)
            if rel is None:
                break
            if rel.join_table and rel.join_table not in extra_join_tables:
                extra_join_tables.append(rel.join_table)
                resolved_any = True
            if rel.target_type:
                target_ent = _lookup_entity(rel.target_type)
                if target_ent is not None:
                    cur_ent = target_ent
                    _record_entity(target_ent, None)
                    resolved_any = True
                else:
                    break
        if resolved_any and alias:
            alias_to_entity[alias] = cur_ent
        return resolved_any

    idx = 0
    total = len(tokens)
    in_from = head == "FROM"
    expecting_source = head == "FROM"
    while idx < total:
        tok = tokens[idx]
        upper = tok.upper()

        if upper == "FROM":
            in_from = True
            expecting_source = True
            idx += 1
            continue

        if upper in {"WHERE", "GROUP", "ORDER", "HAVING"}:
            in_from = False
            expecting_source = False
            idx += 1
            continue

        if in_from and tok == ",":
            expecting_source = True
            idx += 1
            continue

        if upper == "JOIN":
            expecting_source = True
            idx += 1
            if idx < total and tokens[idx].upper() == "FETCH":
                idx += 1
            continue

        # JPA 1.0/2.0 collection member declaration: IN ( p.categories ) c
        if (
            in_from
            and expecting_source
            and upper == "IN"
            and idx + 3 < total
            and tokens[idx + 1] == "("
        ):
            path_tok = tokens[idx + 2]
            close_idx = idx + 3
            alias: str | None = None
            if close_idx < total and tokens[close_idx] == ")":
                next_pos = close_idx + 1
                if next_pos < total and tokens[next_pos].upper() == "AS":
                    next_pos += 1
                if next_pos < total and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tokens[next_pos]):
                    alias = tokens[next_pos]
                    idx = next_pos + 1
                else:
                    idx = close_idx + 1
                _resolve_path_expr(path_tok, alias)
                expecting_source = False
                continue

        if expecting_source:
            if upper in {"INNER", "LEFT", "RIGHT", "OUTER", "FETCH"}:
                idx += 1
                continue
            alias_pos = idx + 1
            if alias_pos < total and tokens[alias_pos].upper() == "AS":
                alias_pos += 1
            alias_tok = (
                tokens[alias_pos]
                if alias_pos < total
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tokens[alias_pos])
                and tokens[alias_pos].upper() not in SQL_KEYWORDS
                else None
            )
            if "." in tok and _resolve_path_expr(tok, alias_tok):
                expecting_source = False
                idx = (alias_pos + 1) if alias_tok else (idx + 1)
                continue
            ent = _lookup_entity(tok)
            if ent is not None:
                _record_entity(ent, alias_tok)
                expecting_source = False
                idx = (alias_pos + 1) if alias_tok else (idx + 1)
                continue
            expecting_source = False

        # Also inspect dotted path navigation in WHERE/SELECT clauses for implicit @JoinTable usage.
        if "." in tok and not expecting_source:
            _resolve_path_expr(tok, None)

        idx += 1

    if not matched_entities:
        return JpqlResolution("unknown", "unresolved_jpql", (), ())
    return JpqlResolution(
        "read",
        "jpql_select",
        tuple(matched_entities),
        tuple(extra_join_tables),
    )


# ---------------------------------------------------------------------------
# 6. Tree-sitter Java JPA / Panache / JDBC AST parser
# ---------------------------------------------------------------------------


@cache
def _java_parser() -> Parser:
    language = Language(tree_sitter_java.language())
    return Parser(language)


def _node_text(node: Node | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", errors="replace")


def _node_span(node: Node, repo_id: str, commit_sha: str, path: str) -> SourceSpan:
    start_line = node.start_point.row + 1
    end_line = max(start_line, node.end_point.row + (1 if node.end_point.column > 0 else 0))
    return make_span(repo_id, commit_sha, path, start_line, end_line)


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


@dataclass(frozen=True)
class NamedQueryDef:
    name: str
    query: str
    is_native: bool
    result_class: str | None
    owner_class: str | None
    span: SourceSpan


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
class ParsedJavaComponent:
    entities: dict[str, JpaEntityMeta] = field(default_factory=dict)
    embeddables: set[str] = field(default_factory=set)
    named_queries: dict[str, NamedQueryDef] = field(default_factory=dict)
    operations: list[RawJavaDbOperation] = field(default_factory=list)


@dataclass
class _AnnotationInfo:
    name: str
    values: dict[str, Node]
    node: Node


def _simple_type_name(raw_type: str) -> str:
    base = raw_type.strip()
    if "<" in base:
        base = base.split("<", 1)[0].strip()
    if "[" in base:
        base = base.split("[", 1)[0].strip()
    if "." in base:
        base = base.rsplit(".", 1)[-1].strip()
    return base


def _generic_arg_type(raw_type: str) -> str | None:
    if "<" not in raw_type or ">" not in raw_type:
        return None
    inside = raw_type.split("<", 1)[1].rsplit(">", 1)[0].strip()
    if not inside or "," in inside or "?" in inside:
        return None
    return _simple_type_name(inside)


def _extract_annotations(modifiers_owner: Node) -> list[_AnnotationInfo]:
    annotations: list[_AnnotationInfo] = []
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


def _parse_annotation(node: Node) -> _AnnotationInfo | None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    simple_name = _node_text(name_node).rsplit(".", 1)[-1]
    values: dict[str, Node] = {}
    args = node.child_by_field_name("arguments")
    if args is not None:
        for arg in args.named_children:
            if arg.type == "element_value_pair":
                k_node = arg.child_by_field_name("key")
                v_node = arg.child_by_field_name("value")
                if k_node is not None and v_node is not None:
                    values[_node_text(k_node)] = v_node
            else:
                values["value"] = arg
    return _AnnotationInfo(name=simple_name, values=values, node=node)


def _eval_string_expr(
    node: Node | None,
    constants: dict[str, str],
    current_class: str | None = None,
    local_strings: dict[str, str] | None = None,
) -> str | None:
    if node is None:
        return None
    ntype = node.type
    if ntype in ("string_literal", "multiline_string_literal"):
        return _unquote_java_string(_node_text(node))
    if ntype == "parenthesized_expression":
        inner = node.named_child(0) if node.named_child_count else None
        return _eval_string_expr(inner, constants, current_class, local_strings)
    if ntype == "binary_expression":
        raw = _node_text(node)
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is not None and right is not None and "+" in raw:
            l_val = _eval_string_expr(left, constants, current_class, local_strings)
            r_val = _eval_string_expr(right, constants, current_class, local_strings)
            if l_val is not None and r_val is not None:
                return l_val + r_val
        return None
    if ntype == "identifier":
        ident = _node_text(node)
        if local_strings and ident in local_strings:
            return local_strings[ident]
        if current_class and f"{current_class}.{ident}" in constants:
            return constants[f"{current_class}.{ident}"]
        return constants.get(ident)
    if ntype == "field_access":
        obj = _node_text(node.child_by_field_name("object"))
        fld = _node_text(node.child_by_field_name("field"))
        if obj == "this" and current_class:
            return constants.get(f"{current_class}.{fld}")
        simple_obj = obj.rsplit(".", 1)[-1]
        return constants.get(f"{simple_obj}.{fld}")
    return None


def _extract_class_literal(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "class_literal":
        type_child = node.named_child(0) if node.named_child_count else None
        if type_child is not None:
            return _simple_type_name(_node_text(type_child))
    text = _node_text(node).strip()
    if text.endswith(".class"):
        return _simple_type_name(text.removesuffix(".class"))
    return None


@dataclass
class _ClassAstContext:
    repo_id: str
    commit_sha: str
    path: str
    package_name: str
    class_name: str
    qualified_name: str
    superclass_name: str | None
    node: Node
    span: SourceSpan
    annotations: list[_AnnotationInfo]
    is_transactional_class: bool
    field_types: dict[str, str] = field(default_factory=dict)
    em_fields: dict[str, str | None] = field(default_factory=dict)
    jdbc_fields: set[str] = field(default_factory=set)
    method_return_types: dict[str, str] = field(default_factory=dict)


def _walk_named_declarations(root: Node, package_name: str) -> list[tuple[Node, str, str]]:
    """Find top-level and nested class_declaration nodes with their qualified names."""
    found: list[tuple[Node, str, str]] = []

    def _visit(node: Node, prefix: str) -> None:
        for child in node.named_children:
            if child.type == "class_declaration":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    cname = _node_text(name_node)
                    qname = f"{prefix}.{cname}" if prefix else cname
                    found.append((child, cname, qname))
                    body = child.child_by_field_name("body")
                    if body is not None:
                        _visit(body, qname)
            elif child.type in ("class_body", "program"):
                _visit(child, prefix)

    _visit(root, package_name)
    return found


def parse_java_database_facts(
    java_files: list[tuple[str, str, str, str]],
) -> ParsedJavaComponent:
    """Two-pass Tree-sitter extraction over (repo_id, commit_sha, path, content) Java files."""
    parser = _java_parser()
    result = ParsedJavaComponent()
    constants: dict[str, str] = {}
    parsed_classes: list[_ClassAstContext] = []

    # Sub-pass 1A: Parse ASTs and collect static final String constants across all classes.
    file_trees: list[tuple[str, str, str, Node, str]] = []
    for repo_id, commit_sha, path, content in java_files:
        tree = parser.parse(content.encode("utf-8"))
        pkg = ""
        for child in tree.root_node.named_children:
            if child.type == "package_declaration":
                for sub in child.named_children:
                    if sub.type in ("scoped_identifier", "identifier"):
                        pkg = _node_text(sub)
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
                if _simple_type_name(_node_text(type_node)) != "String":
                    continue
                for decl in member.named_children:
                    if decl.type == "variable_declarator":
                        v_name = _node_text(decl.child_by_field_name("name"))
                        v_val = _eval_string_expr(
                            decl.child_by_field_name("value"), constants, cname
                        )
                        if v_name and v_val is not None:
                            constants[f"{cname}.{v_name}"] = v_val
                            constants.setdefault(v_name, v_val)

    # Sub-pass 1B: Collect JPA @Entity/@Table/@JoinTable/@NamedQuery metadata and class members.
    for repo_id, commit_sha, path, root_node, pkg in file_trees:
        for cls_node, cname, qname in _walk_named_declarations(root_node, pkg):
            cls_span = _node_span(cls_node, repo_id, commit_sha, path)
            anns = _extract_annotations(cls_node)
            ann_by_name = {a.name: a for a in anns}

            superclass_name: str | None = None
            sc_node = cls_node.child_by_field_name("superclass")
            if sc_node is not None:
                sc_text = _node_text(sc_node).removeprefix("extends").strip()
                superclass_name = _simple_type_name(sc_text) or None

            is_transactional_class = bool(
                {"Transactional", "Stateless", "Singleton"} & set(ann_by_name)
            )
            cls_ctx = _ClassAstContext(
                repo_id=repo_id,
                commit_sha=commit_sha,
                path=path,
                package_name=pkg,
                class_name=cname,
                qualified_name=qname,
                superclass_name=superclass_name,
                node=cls_node,
                span=cls_span,
                annotations=anns,
                is_transactional_class=is_transactional_class,
            )

            # Extract @NamedQuery / @NamedQueries / @NamedNativeQuery / @NamedNativeQueries
            for ann in anns:
                _collect_named_queries_from_annotation(
                    ann, cname, constants, repo_id, commit_sha, path, result.named_queries
                )

            if "Embeddable" in ann_by_name:
                result.embeddables.add(cname)

            entity_meta: JpaEntityMeta | None = None
            if "Entity" in ann_by_name:
                ent_ann = ann_by_name["Entity"]
                ent_name = _eval_string_expr(ent_ann.values.get("name"), constants, cname) or cname
                explicit_table: str | None = None
                schema_name: str | None = None
                if "Table" in ann_by_name:
                    tbl_ann = ann_by_name["Table"]
                    explicit_table = _eval_string_expr(tbl_ann.values.get("name"), constants, cname)
                    schema_name = _eval_string_expr(tbl_ann.values.get("schema"), constants, cname)
                inh_strategy: str | None = None
                if "Inheritance" in ann_by_name:
                    strat_node = ann_by_name["Inheritance"].values.get("strategy")
                    if strat_node is not None:
                        inh_strategy = _node_text(strat_node).rsplit(".", 1)[-1]
                entity_meta = JpaEntityMeta(
                    class_name=cname,
                    qualified_name=qname,
                    entity_name=ent_name,
                    explicit_table=explicit_table,
                    schema_name=schema_name,
                    superclass_name=superclass_name,
                    inheritance_strategy=inh_strategy,
                    is_panache=superclass_name in PANACHE_BASE_TYPES,
                    span=cls_span,
                )
                for ann in anns:
                    if ann.name == "SecondaryTable":
                        st_name = _eval_string_expr(ann.values.get("name"), constants, cname)
                        if st_name:
                            entity_meta.secondary_tables.append(
                                (st_name, _node_span(ann.node, repo_id, commit_sha, path))
                            )

            body = cls_node.child_by_field_name("body")
            if body is not None:
                for member in body.named_children:
                    if member.type == "field_declaration":
                        raw_type = _node_text(member.child_by_field_name("type"))
                        simple_t = _simple_type_name(raw_type)
                        elem_t = _generic_arg_type(raw_type)
                        f_anns = _extract_annotations(member)
                        pu_hint = _persistence_unit_from_annotations(f_anns, constants, cname)
                        join_tbl = _join_table_from_annotations(
                            f_anns, constants, cname, repo_id, commit_sha, path
                        )
                        for decl in member.named_children:
                            if decl.type != "variable_declarator":
                                continue
                            fname = _node_text(decl.child_by_field_name("name"))
                            if not fname:
                                continue
                            cls_ctx.field_types[fname] = raw_type
                            if simple_t == "EntityManager":
                                cls_ctx.em_fields[fname] = pu_hint
                            elif simple_t in {
                                "DataSource",
                                "Connection",
                                "PreparedStatement",
                                "Statement",
                            }:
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
                        m_name = _node_text(member.child_by_field_name("name"))
                        ret_type = _node_text(member.child_by_field_name("type"))
                        if m_name and ret_type:
                            cls_ctx.method_return_types[m_name] = ret_type
                        if entity_meta is not None:
                            m_anns = _extract_annotations(member)
                            join_tbl = _join_table_from_annotations(
                                m_anns, constants, cname, repo_id, commit_sha, path
                            )
                            if join_tbl is not None:
                                entity_meta.join_tables.append(join_tbl)
                                prop_name = _getter_property_name(m_name)
                                if prop_name:
                                    elem_t = _generic_arg_type(ret_type) or _simple_type_name(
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

            parsed_classes.append(cls_ctx)

    # Propagate Panache base flag through entity inheritance.
    for ent in list(result.entities.values()):
        cur = ent.superclass_name
        visited: set[str] = set()
        while cur and cur not in visited:
            visited.add(cur)
            if cur in PANACHE_BASE_TYPES:
                ent.is_panache = True
                break
            parent = result.entities.get(cur)
            cur = parent.superclass_name if parent else None

    # Pass 2: Extract database access operations inside methods & constructors.
    for cls_ctx in parsed_classes:
        body = cls_ctx.node.child_by_field_name("body")
        if body is None:
            continue
        for member in body.named_children:
            if member.type not in ("method_declaration", "constructor_declaration"):
                continue
            _analyze_callable(cls_ctx, member, constants, result)

    return result


def _getter_property_name(method_name: str) -> str | None:
    if method_name.startswith("get") and len(method_name) > 3:
        first = method_name[3]
        return first.lower() + method_name[4:]
    return None


def _persistence_unit_from_annotations(
    anns: list[_AnnotationInfo], constants: dict[str, str], cname: str
) -> str | None:
    for ann in anns:
        if ann.name == "PersistenceContext":
            return _eval_string_expr(ann.values.get("unitName"), constants, cname)
    return None


def _join_table_from_annotations(
    anns: list[_AnnotationInfo],
    constants: dict[str, str],
    cname: str,
    repo_id: str,
    commit_sha: str,
    path: str,
) -> tuple[str, SourceSpan] | None:
    for ann in anns:
        if ann.name in ("JoinTable", "CollectionTable"):
            jt_name = _eval_string_expr(ann.values.get("name"), constants, cname)
            if jt_name:
                return jt_name, _node_span(ann.node, repo_id, commit_sha, path)
    return None


def _collect_named_queries_from_annotation(
    ann: _AnnotationInfo,
    owner_class: str,
    constants: dict[str, str],
    repo_id: str,
    commit_sha: str,
    path: str,
    dest: dict[str, NamedQueryDef],
) -> None:
    if ann.name in ("NamedQuery", "NamedNativeQuery"):
        q_name = _eval_string_expr(ann.values.get("name"), constants, owner_class)
        q_text = _eval_string_expr(ann.values.get("query"), constants, owner_class)
        res_cls = _extract_class_literal(ann.values.get("resultClass"))
        if q_name and q_text is not None:
            dest[q_name] = NamedQueryDef(
                name=q_name,
                query=q_text,
                is_native=ann.name == "NamedNativeQuery",
                result_class=res_cls,
                owner_class=owner_class,
                span=_node_span(ann.node, repo_id, commit_sha, path),
            )
    elif ann.name in ("NamedQueries", "NamedNativeQueries"):
        val_node = ann.values.get("value")
        if val_node is not None:
            for child in val_node.named_children:
                if child.type in ("annotation", "marker_annotation"):
                    nested = _parse_annotation(child)
                    if nested is not None:
                        _collect_named_queries_from_annotation(
                            nested, owner_class, constants, repo_id, commit_sha, path, dest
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
    cls_ctx: _ClassAstContext,
    callable_node: Node,
    constants: dict[str, str],
    parsed: ParsedJavaComponent,
) -> None:
    block = callable_node.child_by_field_name("body")
    if block is None:
        return

    m_name_node = callable_node.child_by_field_name("name")
    m_name = _node_text(m_name_node) or None
    m_span = _node_span(callable_node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)
    m_anns = _extract_annotations(callable_node)
    is_transactional = cls_ctx.is_transactional_class or any(
        a.name in ("Transactional", "TransactionAttribute") for a in m_anns
    )

    # Default persistence unit hint if class owns a single EntityManager field.
    unique_pu_hints = {hint for hint in cls_ctx.em_fields.values() if hint}
    default_pu_hint = next(iter(unique_pu_hints)) if len(unique_pu_hints) == 1 else None

    local_types: dict[str, str] = dict(cls_ctx.field_types)
    em_vars: dict[str, str | None] = dict(cls_ctx.em_fields)
    jdbc_vars: set[str] = set(cls_ctx.jdbc_fields)
    local_strings: dict[str, str] = {}
    transient_new_vars: set[str] = set()
    persisted_vars: set[str] = set()
    criteria_vars: dict[
        str, tuple[str, str | None]
    ] = {}  # var -> ("read"|"write", entity_name|None)
    query_var_lines: dict[str, int] = {}

    # Method parameters
    params = callable_node.child_by_field_name("parameters")
    if params is not None:
        for param in params.named_children:
            if param.type == "formal_parameter":
                p_type = _node_text(param.child_by_field_name("type"))
                p_name = _node_text(param.child_by_field_name("name"))
                if p_name and p_type:
                    local_types[p_name] = p_type
                    st = _simple_type_name(p_type)
                    if st == "EntityManager":
                        em_vars[p_name] = default_pu_hint
                    elif st in {"DataSource", "Connection", "PreparedStatement", "Statement"}:
                        jdbc_vars.add(p_name)

    all_nodes = _iter_ast(block)

    # Collect local variable declarations, for-each loop variables, and Query execution end lines.
    for node in all_nodes:
        if node.type == "local_variable_declaration":
            raw_t = _node_text(node.child_by_field_name("type"))
            simple_t = _simple_type_name(raw_t)
            gen_t = _generic_arg_type(raw_t)
            for child in node.named_children:
                if child.type != "variable_declarator":
                    continue
                vname = _node_text(child.child_by_field_name("name"))
                val = child.child_by_field_name("value")
                if not vname:
                    continue
                if raw_t and raw_t != "var":
                    local_types[vname] = raw_t
                elif val is not None:
                    inferred = _infer_expr_type(val, local_types, cls_ctx, parsed.entities)
                    if inferred:
                        local_types[vname] = inferred
                        simple_t = _simple_type_name(inferred)
                if simple_t == "EntityManager":
                    em_vars[vname] = default_pu_hint
                elif simple_t in {"DataSource", "Connection", "PreparedStatement", "Statement"}:
                    jdbc_vars.add(vname)
                elif simple_t == "String" and val is not None:
                    s_val = _eval_string_expr(val, constants, cls_ctx.class_name, local_strings)
                    if s_val is not None:
                        local_strings[vname] = s_val
                elif simple_t in ("CriteriaQuery", "CriteriaUpdate", "CriteriaDelete"):
                    ckind = "read" if simple_t == "CriteriaQuery" else "write"
                    ent_cand = gen_t if (gen_t and gen_t in parsed.entities) else None
                    criteria_vars[vname] = (ckind, ent_cand)
                if val is not None and val.type == "object_creation_expression":
                    transient_new_vars.add(vname)
        elif node.type == "enhanced_for_statement":
            f_type = _node_text(node.child_by_field_name("type"))
            f_name = _node_text(node.child_by_field_name("name"))
            if f_name and f_type:
                local_types[f_name] = f_type
        elif node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None:
                lname = _node_text(left)
                if _simple_type_name(local_types.get(lname, "")) == "String":
                    s_val = _eval_string_expr(right, constants, cls_ctx.class_name, local_strings)
                    if s_val is not None:
                        local_strings[lname] = s_val
        elif node.type == "method_invocation":
            inv_name = _node_text(node.child_by_field_name("name"))
            inv_obj = node.child_by_field_name("object")
            inv_args = node.child_by_field_name("arguments")
            if inv_name == "from" and inv_obj is not None and inv_obj.type == "identifier":
                cvar = _node_text(inv_obj)
                if (
                    cvar in criteria_vars
                    and inv_args is not None
                    and inv_args.named_child_count >= 1
                ):
                    from_cls = _extract_class_literal(inv_args.named_child(0))
                    if from_cls and from_cls in parsed.entities:
                        criteria_vars[cvar] = (criteria_vars[cvar][0], from_cls)
            if (
                inv_name in ("getResultList", "getSingleResult", "getResultStream", "executeUpdate")
                and inv_obj is not None
                and inv_obj.type == "identifier"
            ):
                qvar = _node_text(inv_obj)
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
            name = _node_text(obj_node)
            if name in em_vars:
                return True, em_vars[name]
        if obj_node.type == "field_access":
            target = _node_text(obj_node.child_by_field_name("object"))
            fld = _node_text(obj_node.child_by_field_name("field"))
            if target == "this" and fld in cls_ctx.em_fields:
                return True, cls_ctx.em_fields[fld]
        if obj_node.type == "method_invocation":
            called = _node_text(obj_node.child_by_field_name("name"))
            ret = cls_ctx.method_return_types.get(called, "")
            if _simple_type_name(ret) == "EntityManager":
                return True, default_pu_hint
        return False, None

    def _is_jdbc_receiver(obj_node: Node | None) -> bool:
        if obj_node is None:
            return False
        if obj_node.type == "identifier":
            return _node_text(obj_node) in jdbc_vars
        if obj_node.type == "field_access":
            target = _node_text(obj_node.child_by_field_name("object"))
            fld = _node_text(obj_node.child_by_field_name("field"))
            return target == "this" and fld in cls_ctx.jdbc_fields
        return False

    def _span_with_query_execution(inv_node: Node) -> SourceSpan:
        base_span = _node_span(inv_node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)
        parent = inv_node.parent
        if parent is not None and parent.type == "variable_declarator":
            qvar = _node_text(parent.child_by_field_name("name"))
            if qvar in query_var_lines and query_var_lines[qvar] > base_span.end_line:
                return make_span(
                    cls_ctx.repo_id,
                    cls_ctx.commit_sha,
                    cls_ctx.path,
                    base_span.start_line,
                    query_var_lines[qvar],
                )
        return base_span

    # Inspect method invocations for JPA EntityManager, Panache, and JDBC calls.
    for node in all_nodes:
        if node.type != "method_invocation":
            continue
        inv_name = _node_text(node.child_by_field_name("name"))
        inv_obj = node.child_by_field_name("object")
        inv_args = node.child_by_field_name("arguments")
        arg0 = (
            inv_args.named_child(0)
            if inv_args is not None and inv_args.named_child_count >= 1
            else None
        )
        span = _node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path)

        is_em, pu_hint = _is_em_receiver(inv_obj)
        if is_em:
            if inv_name in ("find", "getReference"):
                cls_lit = _extract_class_literal(arg0)
                if cls_lit and cls_lit in parsed.entities:
                    _emit("jpa_find", span, pu_hint=pu_hint, target_entity=cls_lit)
                else:
                    _emit("unknown_operation", span, pu_hint=pu_hint)
            elif inv_name in ("persist", "merge", "remove", "refresh"):
                if arg0 is not None and arg0.type == "identifier":
                    persisted_vars.add(_node_text(arg0))
                ent_type = _infer_expr_type(arg0, local_types, cls_ctx, parsed.entities)
                simple_ent = _simple_type_name(ent_type) if ent_type else None
                op_map: dict[str, Any] = {
                    "persist": "jpa_persist",
                    "merge": "jpa_merge",
                    "remove": "jpa_remove",
                    "refresh": "jpa_refresh",
                }
                if simple_ent and simple_ent in parsed.entities:
                    _emit(op_map[inv_name], span, pu_hint=pu_hint, target_entity=simple_ent)
                else:
                    _emit("unknown_operation", span, pu_hint=pu_hint)
            elif inv_name == "createNamedQuery":
                q_name = _eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                q_span = _span_with_query_execution(node)
                if q_name:
                    _emit("jpa_named_query", q_span, pu_hint=pu_hint, query_name=q_name)
                else:
                    _emit("unknown_operation", q_span, pu_hint=pu_hint)
            elif inv_name == "createQuery":
                q_span = _span_with_query_execution(node)
                if (
                    arg0 is not None
                    and arg0.type == "identifier"
                    and _node_text(arg0) in criteria_vars
                ):
                    ckind, cent = criteria_vars[_node_text(arg0)]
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
                    q_text = _eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                    if q_text is not None:
                        _emit("jpa_query", q_span, pu_hint=pu_hint, query_text=q_text)
                    else:
                        _emit("unknown_operation", q_span, pu_hint=pu_hint)
            elif inv_name == "createNativeQuery":
                q_span = _span_with_query_execution(node)
                q_text = _eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
                if q_text is not None:
                    _emit("jpa_native_query", q_span, pu_hint=pu_hint, query_text=q_text)
                else:
                    _emit("unknown_operation", q_span, pu_hint=pu_hint)
            continue

        # Panache static or instance persistence methods
        if inv_obj is not None and (
            inv_name in PANACHE_READ_METHODS or inv_name in PANACHE_WRITE_METHODS
        ):
            obj_ident = _node_text(inv_obj).rsplit(".", 1)[-1]
            panache_ent: JpaEntityMeta | None = None
            if obj_ident in parsed.entities and parsed.entities[obj_ident].is_panache:
                panache_ent = parsed.entities[obj_ident]
            else:
                obj_type = _infer_expr_type(inv_obj, local_types, cls_ctx, parsed.entities)
                st = _simple_type_name(obj_type) if obj_type else ""
                if st in parsed.entities and parsed.entities[st].is_panache:
                    panache_ent = parsed.entities[st]
            if panache_ent is not None:
                if inv_obj.type == "identifier":
                    persisted_vars.add(_node_text(inv_obj))
                p_kind = "panache_read" if inv_name in PANACHE_READ_METHODS else "panache_write"
                _emit(p_kind, span, target_entity=panache_ent.class_name)
                continue

        # JDBC Connection / Statement methods
        if (
            _is_jdbc_receiver(inv_obj)
            and inv_name
            in (
                "prepareStatement",
                "prepareCall",
                "executeQuery",
                "executeUpdate",
                "execute",
            )
            and arg0 is not None
        ):
            sql_str = _eval_string_expr(arg0, constants, cls_ctx.class_name, local_strings)
            if sql_str is not None:
                j_kind = "jdbc_update" if inv_name == "executeUpdate" else "jdbc_query"
                _emit(j_kind, span, query_text=sql_str)
            else:
                _emit("unknown_operation", span)

    # Managed-entity dirty-checking mutations inside @Transactional / @Stateless persistence beans.
    class_uses_persistence = bool(cls_ctx.em_fields)
    if is_transactional and class_uses_persistence:
        for node in all_nodes:
            if node.type == "method_invocation":
                inv_name = _node_text(node.child_by_field_name("name"))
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
                        vname = _node_text(inv_obj)
                        if vname in transient_new_vars or vname in persisted_vars:
                            continue
                        if params is not None and any(
                            _node_text(p.child_by_field_name("name")) == vname
                            for p in params.named_children
                            if p.type == "formal_parameter"
                        ):
                            continue
                    ent_t = _infer_expr_type(inv_obj, local_types, cls_ctx, parsed.entities)
                    st = _simple_type_name(ent_t) if ent_t else None
                    if st and st in parsed.entities:
                        _emit(
                            "jpa_dirty_write",
                            _node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path),
                            target_entity=st,
                        )
            elif node.type == "assignment_expression":
                left = node.child_by_field_name("left")
                if left is not None and left.type == "field_access":
                    obj = left.child_by_field_name("object")
                    if obj is not None and obj.type == "identifier":
                        vname = _node_text(obj)
                        if vname in transient_new_vars or vname in persisted_vars:
                            continue
                        if params is not None and any(
                            _node_text(p.child_by_field_name("name")) == vname
                            for p in params.named_children
                            if p.type == "formal_parameter"
                        ):
                            continue
                        ent_t = _infer_expr_type(obj, local_types, cls_ctx, parsed.entities)
                        st = _simple_type_name(ent_t) if ent_t else None
                        if st and st in parsed.entities:
                            _emit(
                                "jpa_dirty_write",
                                _node_span(node, cls_ctx.repo_id, cls_ctx.commit_sha, cls_ctx.path),
                                target_entity=st,
                            )


def _infer_expr_type(
    node: Node | None,
    local_types: dict[str, str],
    cls_ctx: _ClassAstContext,
    entities: dict[str, JpaEntityMeta],
) -> str | None:
    if node is None:
        return None
    ntype = node.type
    if ntype == "identifier":
        return local_types.get(_node_text(node))
    if ntype == "parenthesized_expression":
        inner = node.named_child(0) if node.named_child_count else None
        return _infer_expr_type(inner, local_types, cls_ctx, entities)
    if ntype == "cast_expression":
        t_node = node.child_by_field_name("type")
        return _node_text(t_node) if t_node is not None else None
    if ntype == "object_creation_expression":
        t_node = node.child_by_field_name("type")
        return _node_text(t_node) if t_node is not None else None
    if ntype == "field_access":
        obj = _node_text(node.child_by_field_name("object"))
        fld = _node_text(node.child_by_field_name("field"))
        if obj == "this":
            return cls_ctx.field_types.get(fld)
    if ntype == "method_invocation":
        mname = _node_text(node.child_by_field_name("name"))
        obj = node.child_by_field_name("object")
        args = node.child_by_field_name("arguments")
        if mname in ("find", "getReference") and args is not None and args.named_child_count >= 1:
            return _extract_class_literal(args.named_child(0))
        if mname == "merge" and args is not None and args.named_child_count >= 1:
            return _infer_expr_type(args.named_child(0), local_types, cls_ctx, entities)
        if obj is None or _node_text(obj) == "this":
            return cls_ctx.method_return_types.get(mname)
        owner_type = _infer_expr_type(obj, local_types, cls_ctx, entities)
        simple_owner = _simple_type_name(owner_type) if owner_type else None
        if simple_owner and simple_owner in entities:
            prop = _getter_property_name(mname)
            if prop and prop in entities[simple_owner].field_relations:
                return entities[simple_owner].field_relations[prop].target_type
    return None
