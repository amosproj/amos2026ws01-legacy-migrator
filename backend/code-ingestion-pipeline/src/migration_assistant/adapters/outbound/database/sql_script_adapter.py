"""SQL DDL & seed script binding and database access adapter (#183)."""

from __future__ import annotations

import re

from migration_assistant.application.ports.database_extraction import (
    DatabaseAccessAdapter,
    DatabaseBindingAdapter,
    SqlQueryParser,
)
from migration_assistant.domain.database import (
    AnalyzedQuery,
    CandidateDatastoreBinding,
    ComponentAccessInput,
    ComponentAccessOutput,
    ComponentBindingInput,
    ComponentExtractionCache,
    NormalizedSourceFile,
    build_access_operation,
    make_candidate_binding,
    make_span,
)
from shared_contracts.source_file import source_lines
from shared_contracts.source_span import SourceSpan

_DOCKER_ENV_RE = re.compile(r"^\s*ENV\s+([A-Za-z_][A-Za-z0-9_]*)\s*[=\s]\s*([^\s#]+)", re.I)
_SHELL_DB2_CONNECT_RE = re.compile(r"\bdb2\s+connect\s+to\s+([A-Za-z0-9_]+)", re.I)


class SqlScriptAdapter(DatabaseBindingAdapter, DatabaseAccessAdapter):
    """Extracts standalone SQL component bindings and ``.sql`` DDL/seed initialization facts."""

    adapter_name = "sql-script"

    def __init__(self, sql_parser: SqlQueryParser) -> None:
        self._sql_parser = sql_parser

    def _parse_component_sql(
        self,
        files: list[NormalizedSourceFile],
        cache: ComponentExtractionCache,
    ) -> dict[str, list[tuple[AnalyzedQuery, SourceSpan]]]:
        if cache.parsed_sql_by_path is not None:
            return cache.parsed_sql_by_path

        parsed_by_path: dict[str, list[tuple[AnalyzedQuery, SourceSpan]]] = {}
        for src in files:
            if src.language == "sql" or src.path.endswith(".sql"):
                stmts: list[tuple[AnalyzedQuery, SourceSpan]] = []
                for stmt_text, st_line, en_line in self._sql_parser.split_script(src.content):
                    analyzed = self._sql_parser.analyze_sql(stmt_text, is_script_file=True)
                    if analyzed is None:
                        continue
                    span = make_span(src.repo_id, src.commit_sha, src.path, st_line, en_line)
                    stmts.append((analyzed, span))
                parsed_by_path[src.path] = stmts
        cache.parsed_sql_by_path = parsed_by_path
        return parsed_by_path

    def extract_bindings(self, ctx: ComponentBindingInput) -> list[CandidateDatastoreBinding]:
        sql_by_path = self._parse_component_sql(ctx.files, ctx.cache)
        connected_dbs: list[tuple[str, SourceSpan]] = [
            (analyzed.connected_database, span)
            for stmts in sql_by_path.values()
            for analyzed, span in stmts
            if analyzed.connected_database
        ]
        if not sql_by_path and not connected_dbs:
            return []

        rules = ctx.rules.standalone_sql
        env_key_to_kind = {
            ek.upper(): vkind for vkind, keys in rules.env_database_keys.items() for ek in keys
        }

        kind: str | None = None
        db_name: str | None = None
        spans: list[SourceSpan] = []
        file_ids: set[str] = set()

        for src in ctx.files:
            is_dockerfile = src.language == "dockerfile" or any(
                src.name.startswith(pref) for pref in rules.dockerfile_prefixes
            )
            if is_dockerfile:
                for idx, line in enumerate(source_lines(src.content), start=1):
                    low = line.lower()
                    if low.lstrip().startswith("from "):
                        for kw, vkind in rules.image_vendor_keywords.items():
                            if kw.lower() in low:
                                kind = kind or vkind
                                spans.append(
                                    make_span(src.repo_id, src.commit_sha, src.path, idx, idx)
                                )
                                file_ids.add(src.file_id)
                                break
                    if m := _DOCKER_ENV_RE.match(line):
                        var_name = m.group(1).upper()
                        val = m.group(2).strip("\"'")
                        if var_name in env_key_to_kind:
                            kind = kind or env_key_to_kind[var_name]
                            db_name = db_name or val
                            spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                            file_ids.add(src.file_id)
            elif src.language == "shell" or src.path.endswith(".sh"):
                for idx, line in enumerate(source_lines(src.content), start=1):
                    if line.lstrip().startswith("#"):
                        continue
                    if m := _SHELL_DB2_CONNECT_RE.search(line):
                        kind = kind or "db2"
                        db_name = db_name or m.group(1)
                        spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                        file_ids.add(src.file_id)

        for conn_db, conn_span in connected_dbs:
            kind = kind or "db2"
            db_name = db_name or conn_db
            spans.append(conn_span)

        if not kind or not db_name:
            return []

        canon_db = db_name.lower()
        return [
            make_candidate_binding(
                repo_id=ctx.repo_id,
                binding_name=canon_db,
                kind=kind,
                host=None,
                port=None,
                database_name=db_name,
                canonical_database_name=canon_db,
                resolution_status="resolved",
                raw_locator=db_name,
                file_ids=file_ids,
                spans=spans,
                standalone_fallback=True,
            )
        ]

    def extract_access(self, ctx: ComponentAccessInput) -> ComponentAccessOutput:
        sql_by_path = self._parse_component_sql(ctx.files, ctx.cache)
        output = ComponentAccessOutput()
        for src in ctx.files:
            if src.path not in sql_by_path:
                continue
            for analyzed, st_span in sql_by_path[src.path]:
                if not analyzed.tables:
                    if analyzed.connected_database and analyzed.operation == "sql_ddl":
                        output.operations.append(
                            build_access_operation(
                                access_kind="init",
                                operation="sql_ddl",
                                source_span=st_span,
                                file_id=src.file_id,
                                seed_script_path=src.path,
                            )
                        )
                    continue
                for tref in analyzed.tables:
                    output.operations.append(
                        build_access_operation(
                            access_kind="init" if analyzed.access_kind != "unknown" else "unknown",
                            operation=analyzed.operation,
                            source_span=st_span,
                            table_name=tref.name,
                            schema_name=tref.schema_name,
                            naming_source="sql",
                            file_id=src.file_id,
                            seed_script_path=src.path,
                        )
                    )
        return output
