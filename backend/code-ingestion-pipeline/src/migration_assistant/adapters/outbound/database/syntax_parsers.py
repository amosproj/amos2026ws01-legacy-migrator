"""Library-backed concrete syntax parsers for SQL/JPQL, .properties, .env, XML, and YAML (#183)."""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Mapping
from typing import Any
from xml.parsers import expat

import javaproperties
import sqlglot
import yaml
import yaml.resolver
from dotenv.parser import parse_stream as parse_dotenv_stream
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.tokens import Token, TokenType

from migration_assistant.application.ports.database_extraction import (
    ComposeConfigParser,
    JpqlQueryParser,
    KeyValueConfigParser,
    SqlQueryParser,
    XmlConfigParser,
)
from migration_assistant.domain.database import (
    AnalyzedQuery,
    ComposeDatastoreService,
    DatabaseRulesCatalog,
    JpaEntityMeta,
    JpqlResolution,
    KeyValueEntry,
    SqlTableRef,
    XmlElement,
    make_span,
)

logger = logging.getLogger(__name__)

_DB2_ISOLATION_SUFFIX_RE = re.compile(r"\s+WITH\s+(?:UR|CS|RS|RR)\s*$", re.IGNORECASE)
_DB2_TABLESPACE_CLAUSE_RE = re.compile(
    r"\)\s+IN\s+[A-Za-z_][A-Za-z0-9_]*(?:\s+INDEX\s+IN\s+[A-Za-z_][A-Za-z0-9_]*)?\s*$",
    re.IGNORECASE,
)
_IDENT_VALID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
_CONTROL_HEADS = frozenset({"SET", "COMMIT", "ROLLBACK", "TERMINATE", "GRANT", "REVOKE", "ECHO"})
_DDL_SKIP_MODIFIERS = frozenset({"IF", "NOT", "EXISTS", "ONLY", "TEMPORARY", "TEMP", "GLOBAL"})


def _normalize_newlines(content: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n")


# ---------------------------------------------------------------------------
# 1. SQL & JPQL parser backed by sqlglot
# ---------------------------------------------------------------------------


def _table_ref_from_exp(tbl: exp.Table | None) -> SqlTableRef | None:
    if tbl is None:
        return None
    tname = (tbl.name or "").strip()
    if not tname or not _IDENT_VALID_RE.fullmatch(tname):
        return None
    schema = (tbl.db or "").strip() or None
    return SqlTableRef(name=tname, schema_name=schema)


def _dedupe_table_refs(refs: list[SqlTableRef]) -> tuple[SqlTableRef, ...]:
    deduped: list[SqlTableRef] = []
    seen: set[tuple[str | None, str]] = set()
    for ref in refs:
        key = ((ref.schema_name or "").lower() or None, ref.name.lower())
        if key not in seen:
            seen.add(key)
            deduped.append(ref)
    return tuple(deduped)


def _table_ref_from_tokens(tokens: list[Token], start_idx: int) -> SqlTableRef | None:
    idx = start_idx
    total = len(tokens)
    while idx < total and tokens[idx].text.upper() in _DDL_SKIP_MODIFIERS:
        idx += 1
    if idx >= total:
        return None
    first = tokens[idx].text.strip()
    if idx + 2 < total and tokens[idx + 1].token_type == TokenType.DOT:
        second = tokens[idx + 2].text.strip()
        if _IDENT_VALID_RE.fullmatch(first) and _IDENT_VALID_RE.fullmatch(second):
            return SqlTableRef(name=second, schema_name=first)
    if _IDENT_VALID_RE.fullmatch(first):
        return SqlTableRef(name=first, schema_name=None)
    return None


def _normalize_jpql_for_sqlglot(jpql: str) -> str:
    """Normalize JPQL-specific surface syntax into ANSI SQL accepted by sqlglot."""
    norm = re.sub(r"\?(\d+)", r":p\1", jpql)
    norm = re.sub(r"\bJOIN\s+FETCH\b", "JOIN", norm, flags=re.IGNORECASE)
    norm = re.sub(
        r",\s*IN\s*\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\)",
        r" JOIN \1",
        norm,
        flags=re.IGNORECASE,
    )
    norm = re.sub(
        r"\bFROM\s+IN\s*\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\)",
        r"FROM \1",
        norm,
        flags=re.IGNORECASE,
    )
    norm = re.sub(r"^\s*DELETE\s+(?!FROM\b)", "DELETE FROM ", norm, flags=re.IGNORECASE)
    if re.match(r"^\s*FROM\b", norm, flags=re.IGNORECASE):
        norm = "SELECT * " + norm.lstrip()
    return norm


class SqlglotSqlQueryParser(SqlQueryParser):
    """SQL syntax parser powered by ``sqlglot`` (comment-safe AST + scope resolution)."""

    def split_script(self, content: str) -> list[tuple[str, int, int]]:
        normalized = _normalize_newlines(content)
        if not normalized.strip():
            return []
        try:
            tokens = sqlglot.tokenize(normalized)
        except SqlglotError as exc:
            logger.warning(
                "sqlglot failed to tokenize SQL script; returning full script as one statement: %s",
                exc,
            )
            line_count = max(1, normalized.count("\n") + 1)
            return [(normalized.strip(), 1, line_count)]

        statements: list[tuple[str, int, int]] = []
        chunk: list[Token] = []
        for tok in tokens:
            if tok.token_type == TokenType.SEMICOLON:
                if chunk:
                    stmt = normalized[chunk[0].start : chunk[-1].end + 1].strip()
                    if stmt:
                        start_line = normalized.count("\n", 0, chunk[0].start) + 1
                        end_line = max(
                            start_line,
                            normalized.count("\n", 0, chunk[-1].end + 1) + 1,
                        )
                        statements.append((stmt, start_line, end_line))
                    chunk.clear()
            else:
                chunk.append(tok)

        if chunk:
            stmt = normalized[chunk[0].start : chunk[-1].end + 1].strip()
            if stmt:
                start_line = normalized.count("\n", 0, chunk[0].start) + 1
                end_line = max(
                    start_line,
                    normalized.count("\n", 0, chunk[-1].end + 1) + 1,
                )
                statements.append((stmt, start_line, end_line))
        return statements

    def analyze_sql(self, sql: str, *, is_script_file: bool = False) -> AnalyzedQuery | None:
        raw = sql.strip()
        if not raw:
            return None
        try:
            tokens = [t for t in sqlglot.tokenize(raw) if t.token_type != TokenType.SEMICOLON]
        except SqlglotError as exc:
            logger.warning("sqlglot failed to tokenize SQL statement: %s", exc)
            return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())

        if not tokens:
            return None

        head = tokens[0].text.upper()
        second = tokens[1].text.upper() if len(tokens) > 1 else ""

        # Non-ANSI CLI / Db2 CLP database connection & creation directives
        if head == "CONNECT" and second == "TO" and len(tokens) >= 3:
            db_name = tokens[2].text.strip()
            return AnalyzedQuery(
                access_kind="init",
                operation="sql_connect",
                tables=(),
                connected_database=db_name or None,
            )
        if head == "CREATE" and second in {"DATABASE", "DB"} and len(tokens) >= 3:
            db_name = tokens[2].text.strip()
            return AnalyzedQuery(
                access_kind="init",
                operation="sql_ddl",
                tables=(),
                connected_database=db_name or None,
            )
        if head in _CONTROL_HEADS:
            return None

        # Strip comment-only edges and Db2-specific trailing clauses before AST parsing
        stmt_body = raw[tokens[0].start : tokens[-1].end + 1].strip()
        stmt_body = _DB2_ISOLATION_SUFFIX_RE.sub("", stmt_body)
        stmt_body = _DB2_TABLESPACE_CLAUSE_RE.sub(")", stmt_body)

        try:
            node = sqlglot.parse_one(stmt_body, error_level=sqlglot.ErrorLevel.IGNORE)
        except SqlglotError as exc:
            logger.warning(
                "sqlglot failed to parse SQL statement; falling back to tokens: %s",
                exc,
            )
            return self._fallback_from_tokens(tokens, is_script_file=is_script_file)

        if isinstance(node, exp.Values):
            return None

        if isinstance(node, exp.Create):
            kind = str(node.args.get("kind") or "").upper()
            if kind in {"DATABASE", "DB"}:
                target = node.this
                db_name = target.name if isinstance(target, exp.Table) else ""
                return AnalyzedQuery(
                    access_kind="init",
                    operation="sql_ddl",
                    tables=(),
                    connected_database=db_name or None,
                )
            if kind == "TABLE":
                inner = node.this.this if isinstance(node.this, exp.Schema) else node.this
                ref = _table_ref_from_exp(inner if isinstance(inner, exp.Table) else None)
                return AnalyzedQuery(
                    access_kind="init",
                    operation="sql_ddl",
                    tables=(ref,) if ref else (),
                )
            if "INDEX" in kind or isinstance(node.this, exp.Index):
                idx_tbl = (
                    node.this.args.get("table")
                    if isinstance(node.this, exp.Index)
                    else node.find(exp.Table)
                )
                ref = _table_ref_from_exp(idx_tbl if isinstance(idx_tbl, exp.Table) else None)
                return AnalyzedQuery(
                    access_kind="init",
                    operation="sql_ddl",
                    tables=(ref,) if ref else (),
                )
            return AnalyzedQuery(access_kind="init", operation="sql_ddl", tables=())

        if isinstance(node, (exp.Alter, exp.Drop)):
            kind = str(node.args.get("kind") or "TABLE").upper()
            if kind == "TABLE" or isinstance(node.this, exp.Table):
                ref = _table_ref_from_exp(node.this if isinstance(node.this, exp.Table) else None)
                return AnalyzedQuery(
                    access_kind="init",
                    operation="sql_ddl",
                    tables=(ref,) if ref else (),
                )
            return AnalyzedQuery(access_kind="init", operation="sql_ddl", tables=())

        if isinstance(node, exp.TruncateTable):
            first_tbl = node.find(exp.Table)
            ref = _table_ref_from_exp(first_tbl)
            return AnalyzedQuery(
                access_kind="init",
                operation="sql_ddl",
                tables=(ref,) if ref else (),
            )

        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Merge)):
            target = node.this
            if isinstance(target, exp.Schema):
                target = target.this
            tbl_node = target if isinstance(target, exp.Table) else node.find(exp.Table)
            ref = _table_ref_from_exp(tbl_node)
            if ref is None:
                return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
            if is_script_file:
                op_name = "sql_seed"
            elif isinstance(node, exp.Insert):
                op_name = "sql_insert"
            elif isinstance(node, exp.Update):
                op_name = "sql_update"
            elif isinstance(node, exp.Delete):
                op_name = "sql_delete"
            else:
                op_name = "sql_merge"
            return AnalyzedQuery(
                access_kind="init" if is_script_file else "write",
                operation=op_name,
                tables=(ref,),
            )

        if isinstance(node, exp.Query):
            cte_names = {
                cte.alias_or_name.lower() for cte in node.find_all(exp.CTE) if cte.alias_or_name
            }
            try:
                scopes = traverse_scope(node)
            except Exception as exc:  # pragma: no cover - defensive guard for sqlglot optimizer
                logger.warning(
                    "sqlglot traverse_scope failed; falling back to AST table scan: %s",
                    exc,
                )
                scopes = []
            raw_tables = (
                [t for sc in scopes for t in sc.tables]
                if scopes
                else list(node.find_all(exp.Table))
            )
            if not raw_tables and node.find(exp.From) is None:
                # Table-less scalar check such as `SELECT 1`.
                return None
            refs = [
                ref
                for t in raw_tables
                if (t.name or "").lower() not in cte_names
                and (ref := _table_ref_from_exp(t)) is not None
            ]
            deduped = _dedupe_table_refs(refs)
            if not deduped:
                return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())
            return AnalyzedQuery(
                access_kind="read",
                operation="sql_select",
                tables=deduped,
            )

        if isinstance(node, exp.Command):
            logger.warning(
                "sqlglot parsed SQL statement as exp.Command; falling back to tokens (head=%s)",
                head,
            )
            return self._fallback_from_tokens(tokens, is_script_file=is_script_file)

        return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())

    def _fallback_from_tokens(
        self,
        tokens: list[Token],
        *,
        is_script_file: bool,
    ) -> AnalyzedQuery:
        """Fallback for vendor-specific DDL commands when sqlglot produces exp.Command."""
        head = tokens[0].text.upper()
        second = tokens[1].text.upper() if len(tokens) > 1 else ""
        logger.warning(
            "Using token fallback for SQL statement (head=%s, second=%s, is_script_file=%s)",
            head,
            second,
            is_script_file,
        )
        if head in {"CREATE", "ALTER", "DROP", "TRUNCATE"}:
            if second == "TABLE" or (head == "TRUNCATE" and second != "TABLE"):
                pos = 2 if second == "TABLE" else 1
                ref = _table_ref_from_tokens(tokens, pos)
                return AnalyzedQuery(
                    access_kind="init",
                    operation="sql_ddl",
                    tables=(ref,) if ref else (),
                )
            if head == "CREATE" and (
                second == "INDEX" or (len(tokens) > 2 and tokens[2].text.upper() == "INDEX")
            ):
                for idx, tok in enumerate(tokens):
                    if tok.text.upper() == "ON" and idx + 1 < len(tokens):
                        ref = _table_ref_from_tokens(tokens, idx + 1)
                        return AnalyzedQuery(
                            access_kind="init",
                            operation="sql_ddl",
                            tables=(ref,) if ref else (),
                        )
            return AnalyzedQuery(access_kind="init", operation="sql_ddl", tables=())
        return AnalyzedQuery(access_kind="unknown", operation="unresolved_sql", tables=())


class SqlglotJpqlQueryParser(JpqlQueryParser):
    """JPQL syntax parser powered by ``sqlglot`` against mapped JPA entities."""

    def analyze_jpql(
        self,
        jpql: str,
        entities_by_name: Mapping[str, JpaEntityMeta],
    ) -> JpqlResolution:
        raw = jpql.strip().rstrip(";").strip()
        if not raw:
            return JpqlResolution("unknown", "unresolved_jpql", (), ())

        def _lookup_entity(token: str) -> JpaEntityMeta | None:
            simple = token.rsplit(".", 1)[-1]
            return entities_by_name.get(token) or entities_by_name.get(simple)

        normalized = _normalize_jpql_for_sqlglot(raw)
        try:
            node = sqlglot.parse_one(normalized, error_level=sqlglot.ErrorLevel.IGNORE)
        except SqlglotError as exc:
            logger.warning("sqlglot failed to parse JPQL statement: %s", exc)
            return JpqlResolution("unknown", "unresolved_jpql", (), ())

        if isinstance(node, exp.Command):
            return JpqlResolution("unknown", "unresolved_jpql", (), ())

        if isinstance(node, exp.Update):
            tbl = node.this if isinstance(node.this, exp.Table) else node.find(exp.Table)
            ent = _lookup_entity(tbl.name) if tbl and tbl.name else None
            if ent is None:
                return JpqlResolution("unknown", "unresolved_jpql", (), ())
            return JpqlResolution("write", "jpql_update", (ent.class_name,), ())

        if isinstance(node, exp.Delete):
            tbl = node.this if isinstance(node.this, exp.Table) else node.find(exp.Table)
            ent = _lookup_entity(tbl.name) if tbl and tbl.name else None
            if ent is None:
                return JpqlResolution("unknown", "unresolved_jpql", (), ())
            return JpqlResolution("write", "jpql_delete", (ent.class_name,), ())

        if not isinstance(node, exp.Query):
            return JpqlResolution("unknown", "unresolved_jpql", (), ())

        matched_entities: list[str] = []
        extra_join_tables: list[str] = []
        alias_to_entity: dict[str, JpaEntityMeta] = {}

        def _record_entity(ent: JpaEntityMeta, alias: str | None) -> None:
            if ent.class_name not in matched_entities:
                matched_entities.append(ent.class_name)
            if alias:
                alias_to_entity[alias] = ent

        def _resolve_segments(segments: list[str], alias: str | None) -> bool:
            if len(segments) < 2:
                return False
            cur_ent = alias_to_entity.get(segments[0])
            if cur_ent is None:
                return False
            resolved_any = False
            for seg in segments[1:]:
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

        # First pass over FROM / JOIN Table AST nodes (roots first, then dotted collection joins).
        table_nodes = list(node.find_all(exp.Table))
        deferred_path_tables: list[exp.Table] = []
        for tbl in table_nodes:
            parts = [p for p in (tbl.catalog, tbl.db, tbl.name) if p]
            if not parts:
                continue
            alias = tbl.alias or None
            if len(parts) == 1:
                ent = _lookup_entity(parts[0])
                if ent is not None:
                    _record_entity(ent, alias)
            else:
                qualified = ".".join(parts)
                ent = _lookup_entity(qualified) if parts[0] not in alias_to_entity else None
                if ent is not None:
                    _record_entity(ent, alias)
                else:
                    deferred_path_tables.append(tbl)

        for tbl in deferred_path_tables:
            parts = [p for p in (tbl.catalog, tbl.db, tbl.name) if p]
            _resolve_segments(parts, tbl.alias or None)

        # Second pass over Column / Dot expressions for implicit relationship navigation.
        for col in node.find_all(exp.Column):
            parts = [p.name for p in col.parts if p.name]
            if len(parts) >= 2:
                _resolve_segments(parts, None)

        if not matched_entities:
            return JpqlResolution("unknown", "unresolved_jpql", (), ())
        return JpqlResolution(
            "read",
            "jpql_select",
            tuple(matched_entities),
            tuple(extra_join_tables),
        )


# ---------------------------------------------------------------------------
# 2. Java .properties parser backed by javaproperties
# ---------------------------------------------------------------------------


class JavaPropertiesConfigParser(KeyValueConfigParser):
    """Java ``.properties`` parser backed by ``javaproperties`` with 1-based line tracking."""

    def parse(self, content: str) -> list[KeyValueEntry]:
        normalized = _normalize_newlines(content)
        entries: list[KeyValueEntry] = []
        current_line = 1
        for element in javaproperties.parse(io.StringIO(normalized)):
            newline_count = element.source.count("\n")
            end_line = current_line + max(
                0,
                newline_count - (1 if element.source.endswith("\n") else 0),
            )
            if isinstance(element, javaproperties.KeyValue):
                raw_key = element.key.strip()
                val = element.value.strip()
                if raw_key:
                    profile: str | None = None
                    key = raw_key
                    if raw_key.startswith("%") and "." in raw_key:
                        prof_part, remainder = raw_key[1:].split(".", 1)
                        if prof_part and remainder:
                            profile = prof_part
                            key = remainder
                    entries.append(
                        KeyValueEntry(
                            key=key,
                            value=val,
                            start_line=current_line,
                            end_line=max(current_line, end_line),
                            profile=profile,
                        )
                    )
            current_line += newline_count
        return entries


# ---------------------------------------------------------------------------
# 3. .env parser backed by python-dotenv
# ---------------------------------------------------------------------------


class DotenvConfigParser(KeyValueConfigParser):
    """``.env`` parser backed by ``python-dotenv`` (``dotenv.parser.parse_stream``)."""

    def parse(self, content: str) -> list[KeyValueEntry]:
        normalized = _normalize_newlines(content)
        entries: list[KeyValueEntry] = []
        for binding in parse_dotenv_stream(io.StringIO(normalized)):
            if binding.error:
                logger.warning(
                    "Skipping invalid .env binding on line %s: %s",
                    binding.original.line,
                    binding.original.string.strip(),
                )
                continue
            if not binding.key or binding.value is None:
                continue
            start_line = max(1, binding.original.line)
            spanned_newlines = binding.original.string.rstrip("\n").count("\n")
            end_line = max(start_line, start_line + spanned_newlines)
            entries.append(
                KeyValueEntry(
                    key=binding.key.strip(),
                    value=binding.value.strip(),
                    start_line=start_line,
                    end_line=end_line,
                )
            )
        return entries


# ---------------------------------------------------------------------------
# 4. Comment-safe XML parser backed by stdlib xml.parsers.expat
# ---------------------------------------------------------------------------


def _local_xml_name(raw_name: str) -> str:
    if "}" in raw_name:
        raw_name = raw_name.rsplit("}", 1)[-1]
    if ":" in raw_name:
        raw_name = raw_name.rsplit(":", 1)[-1]
    return raw_name


class ExpatXmlConfigParser(XmlConfigParser):
    """Comment-safe XML parser backed by ``xml.parsers.expat`` with 1-based line spans."""

    def parse(self, content: str) -> XmlElement | None:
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
        except expat.ExpatError as exc:
            logger.warning("expat failed to parse XML configuration: %s", exc)
            return None
        return root[0] if root else None


# ---------------------------------------------------------------------------
# 5. Docker Compose YAML parser backed by PyYAML + declarative rules
# ---------------------------------------------------------------------------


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


class PyYamlComposeParser(ComposeConfigParser):
    """Line-preserving Docker Compose datastore parser backed by ``PyYAML``."""

    def parse_datastores(
        self,
        content: str,
        *,
        repo_id: str,
        commit_sha: str,
        path: str,
        rules: DatabaseRulesCatalog,
    ) -> list[ComposeDatastoreService]:
        try:
            loaded = yaml.load(content, Loader=_LineLoader)
        except yaml.YAMLError as exc:
            logger.warning("PyYAML failed to parse Compose YAML (%s): %s", path, exc)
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
            for matcher in rules.docker_compose.datastores:
                has_keyword = any(kw.lower() in lower_check for kw in matcher.keywords)
                has_indicator_env = any(ek in env_dict for ek in matcher.indicator_env_keys)
                if has_keyword or has_indicator_env:
                    kind = matcher.kind
                    for db_key in matcher.database_env_keys:
                        if env_dict.get(db_key):
                            db_name = env_dict[db_key]
                            break
                    if db_name is None:
                        db_name = matcher.default_database
                    break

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
