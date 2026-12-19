"""Extract, classify, and resolve database access and datastore dependencies (#183).

Implements Research 3c deterministically over loaded source files and symbol observations:
- Resolves Liberty (``persistence.xml`` -> ``server.xml`` -> ``server.env``), Quarkus
  (``application.properties``), SQL DDL/seed (``createOrderDB.sql``, ``import.sql``),
  and Docker Compose container host bindings.
- Separates confirmed ``read``, confirmed ``write``, ``mapping_only``, ``init``, and
  ``unknown`` access operations, and explicitly represents ``unresolved``, ``ambiguous``,
  and ``unsupported`` datastore bindings with commit-pinned source evidence.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any, Literal

from app.graph_schema.models import compute_file_id, normalize_path
from migration_assistant.adapters.outbound.database_parsers import (
    ComposeDatastoreService,
    EnvValue,
    JpaEntityMeta,
    KeyValueEntry,
    NamedQueryDef,
    ParsedJavaComponent,
    XmlElement,
    active_properties_map,
    analyze_jpql_statement,
    analyze_sql_statement,
    make_span,
    parse_compose_datastores,
    parse_java_database_facts,
    parse_jdbc_url,
    parse_key_value_file,
    parse_xml_elements,
    resolve_placeholders,
    split_sql_statements_with_lines,
)
from migration_assistant.application.graph_context import (
    evidence_id_for_locator,
    evidence_locator_for_span,
)
from migration_assistant.domain.sources import SourceFile
from shared_contracts.records import (
    DatabaseAccessFact,
    DatabaseAccessGraph,
    DatabaseAccessKind,
    DatastoreBindingContext,
    DatastoreContext,
    DatastoreResolutionStatus,
    ExternalSymbolObservationFact,
    Extractor,
    SourceSpan,
    SymbolObservationFact,
    TableContext,
    TableNamingSource,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.source_file import source_lines

DATABASE_EXTRACTOR = Extractor(name="database-access", version="1.0.0")

type EntityFact = (
    SymbolObservationFact | ExternalSymbolObservationFact | UnresolvedSymbolObservationFact
)

_NAMING_PRIORITY: dict[TableNamingSource, int] = {
    "jpa_default": 0,
    "sql": 1,
    "explicit": 2,
}


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


@dataclass(frozen=True)
class _NormalizedSource:
    repo_id: str
    commit_sha: str
    path: str
    name: str
    language: str
    content: str
    file_id: str
    full_span: SourceSpan


def _normalize_sources(
    snapshot_id: str,
    sources: Sequence[SourceFile | Mapping[str, Any]],
) -> list[_NormalizedSource]:
    items: list[_NormalizedSource] = []
    for raw in sources:
        if isinstance(raw, SourceFile):
            repo_id = raw.repo_id
            commit_sha = raw.commit_sha
            path = normalize_path(raw.path)
            language = raw.language
            content = raw.content
        else:
            repo_id = str(raw.get("repoId") or raw.get("repo_id") or "").strip()
            commit_sha = str(raw.get("commitSha") or raw.get("commit_sha") or "").strip()
            path = normalize_path(str(raw.get("path") or ""))
            language = str(raw.get("language") or "")
            content = str(raw.get("content") or "")
        if not repo_id or not commit_sha or not path:
            continue
        line_count = max(1, len(source_lines(content)))
        items.append(
            _NormalizedSource(
                repo_id=repo_id,
                commit_sha=commit_sha,
                path=path,
                name=PurePosixPath(path).name,
                language=language,
                content=content,
                file_id=compute_file_id(snapshot_id, repo_id, path),
                full_span=make_span(repo_id, commit_sha, path, 1, line_count),
            )
        )
    items.sort(key=lambda s: (s.repo_id, s.path))
    return items


def _dedupe_spans(spans: Iterable[SourceSpan]) -> list[SourceSpan]:
    by_key: dict[tuple[str, str, str, int, int, int, int], SourceSpan] = {}
    for sp in spans:
        key = (
            sp.repo_id,
            sp.commit_sha,
            sp.path,
            sp.start_line,
            sp.end_line,
            sp.start_column or 0,
            sp.end_column or 0,
        )
        by_key.setdefault(key, sp)
    return [by_key[k] for k in sorted(by_key)]


def _evidence_lists(spans: Sequence[SourceSpan]) -> tuple[list[SourceSpan], list[str], list[str]]:
    clean_spans = _dedupe_spans(spans)
    locators = sorted({evidence_locator_for_span(sp) for sp in clean_spans})
    ev_ids = sorted({evidence_id_for_locator(loc) for loc in locators})
    return clean_spans, ev_ids, locators


@dataclass
class _ResolvedBinding:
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
    file_ids: set[str] = field(default_factory=set)
    spans: list[SourceSpan] = field(default_factory=list)
    listed_classes: set[str] = field(default_factory=set)
    exclude_unlisted_classes: bool = False
    schema_gen_spans: list[SourceSpan] = field(default_factory=list)
    seed_script_names: dict[str, SourceSpan] = field(default_factory=dict)


@dataclass
class _LibertyDataSourceCandidate:
    jndi_name: str
    ds_id: str | None
    kind: str
    host: str | None
    port: int | None
    database_name: str | None
    raw_locator: str | None
    status: DatastoreResolutionStatus
    reason: str | None
    unresolved_placeholders: list[str]
    file_id: str
    spans: list[SourceSpan]


@dataclass
class _PersistenceUnitDecl:
    unit_name: str
    jndi_name: str | None
    jdbc_url: str | None
    mapping_files: list[str]
    listed_classes: set[str]
    exclude_unlisted: bool
    schema_gen_spans: list[SourceSpan]
    file_id: str
    span: SourceSpan


class _SymbolMatcher:
    """Match Java AST class and method ranges to existing Graphify SymbolObservationFacts."""

    def __init__(self, entities: Mapping[str, EntityFact]) -> None:
        self._by_file: dict[tuple[str, str], list[SymbolObservationFact]] = defaultdict(list)
        for fact in entities.values():
            if isinstance(fact, SymbolObservationFact):
                key = (fact.source_span.repo_id, normalize_path(fact.source_span.path))
                self._by_file[key].append(fact)

    def match_class(self, repo_id: str, path: str, class_name: str, span: SourceSpan) -> str | None:
        candidates = [
            obs
            for obs in self._by_file.get((repo_id, normalize_path(path)), ())
            if obs.kind in {"class", "interface", "enum", "record"} and obs.name == class_name
        ]
        if not candidates:
            return None
        overlapping = [
            obs
            for obs in candidates
            if not (
                obs.source_span.end_line < span.start_line
                or obs.source_span.start_line > span.end_line
            )
        ]
        chosen = overlapping[0] if overlapping else candidates[0]
        return chosen.observation_id

    def match_callable(
        self,
        repo_id: str,
        path: str,
        class_name: str,
        class_span: SourceSpan,
        method_name: str | None,
        method_span: SourceSpan | None,
    ) -> str | None:
        if method_name and method_span is not None:
            candidates = [
                obs
                for obs in self._by_file.get((repo_id, normalize_path(path)), ())
                if obs.kind in {"method", "function"}
                and obs.name.lstrip(".").removesuffix("()") == method_name
            ]
            overlapping = [
                obs
                for obs in candidates
                if not (
                    obs.source_span.end_line < method_span.start_line
                    or obs.source_span.start_line > method_span.end_line
                )
            ]
            if overlapping:
                # Pick tightest enclosing/overlapping method span.
                overlapping.sort(
                    key=lambda o: (
                        abs(o.source_span.start_line - method_span.start_line),
                        o.source_span.end_line - o.source_span.start_line,
                    )
                )
                return overlapping[0].observation_id
            if len(candidates) == 1:
                return candidates[0].observation_id
        return self.match_class(repo_id, path, class_name, class_span)


def _normalize_jndi(jndi: str) -> str:
    clean = jndi.strip()
    if clean.startswith("java:comp/env/"):
        return clean.removeprefix("java:comp/env/")
    return clean


def _parse_liberty_datasources(
    server_xml_files: list[_NormalizedSource],
    env_map: dict[str, EnvValue],
    bootstrap_vars: dict[str, EnvValue],
) -> list[_LibertyDataSourceCandidate]:
    candidates: list[_LibertyDataSourceCandidate] = []
    for src in server_xml_files:
        root = parse_xml_elements(src.content)
        if root is None:
            continue
        var_map = dict(bootstrap_vars)
        for var_el in root.find_all("variable"):
            vname = var_el.attrib.get("name", "").strip()
            vval = var_el.attrib.get("value", var_el.attrib.get("defaultValue", ""))
            if vname and vval is not None:
                var_map[vname] = EnvValue(
                    value=vval,
                    span=make_span(
                        src.repo_id, src.commit_sha, src.path, var_el.start_line, var_el.end_line
                    ),
                )

        # Detect driver hints by jdbcDriver / library IDs inside this server.xml.
        driver_kinds: dict[str, str] = {}
        for lib_el in root.find_all("library"):
            lib_id = lib_el.attrib.get("id", "")
            blob = json.dumps([lib_el.attrib, [c.attrib for c in lib_el.children]]).lower()
            if "db2" in blob:
                driver_kinds[lib_id] = "db2"
            elif "postgres" in blob:
                driver_kinds[lib_id] = "postgresql"
        for drv_el in root.find_all("jdbcDriver"):
            drv_id = drv_el.attrib.get("id", "")
            lib_ref = drv_el.attrib.get("libraryRef", "")
            if lib_ref in driver_kinds:
                driver_kinds[drv_id] = driver_kinds[lib_ref]

        for ds_el in root.find_all("dataSource"):
            raw_jndi = ds_el.attrib.get("jndiName", "").strip()
            ds_id = ds_el.attrib.get("id", "").strip() or None
            jndi = _normalize_jndi(raw_jndi) if raw_jndi else (ds_id or "default")
            ds_span = make_span(
                src.repo_id, src.commit_sha, src.path, ds_el.start_line, ds_el.end_line
            )
            prop_elements = [c for c in ds_el.children if c.tag.startswith("properties")]
            props_attrib: dict[str, str] = {}
            prop_tag = ""
            spans = [ds_span]
            if prop_elements:
                prop_el = prop_elements[-1]
                prop_tag = prop_el.tag.lower()
                props_attrib = dict(prop_el.attrib)
                spans.append(
                    make_span(
                        src.repo_id,
                        src.commit_sha,
                        src.path,
                        prop_el.start_line,
                        prop_el.end_line,
                    )
                )
            else:
                props_attrib = {
                    k: v
                    for k, v in ds_el.attrib.items()
                    if k in {"serverName", "portNumber", "databaseName", "URL", "url"}
                }

            unresolved: list[str] = []
            raw_url = props_attrib.get("URL") or props_attrib.get("url")
            drv_ref = ds_el.attrib.get("jdbcDriverRef", "")
            inferred_kind = "unknown"
            if "db2" in prop_tag or driver_kinds.get(drv_ref) == "db2":
                inferred_kind = "db2"
            elif "postgres" in prop_tag or driver_kinds.get(drv_ref) == "postgresql":
                inferred_kind = "postgresql"
            elif "derby" in prop_tag:
                inferred_kind = "derby"
            elif "mysql" in prop_tag:
                inferred_kind = "mysql"
            elif "oracle" in prop_tag:
                inferred_kind = "oracle"
            elif "sqlserver" in prop_tag:
                inferred_kind = "sqlserver"

            if raw_url:
                res_url = resolve_placeholders(raw_url, env_map=env_map, var_map=var_map)
                spans.extend(res_url.used_spans)
                if res_url.unresolved_placeholders:
                    candidates.append(
                        _LibertyDataSourceCandidate(
                            jndi_name=jndi,
                            ds_id=ds_id,
                            kind=inferred_kind,
                            host=None,
                            port=None,
                            database_name=None,
                            raw_locator=raw_url,
                            status="unresolved",
                            reason="unresolved_placeholder",
                            unresolved_placeholders=list(res_url.unresolved_placeholders),
                            file_id=src.file_id,
                            spans=spans,
                        )
                    )
                    continue
                parsed_url = parse_jdbc_url(res_url.text)
                candidates.append(
                    _LibertyDataSourceCandidate(
                        jndi_name=jndi,
                        ds_id=ds_id,
                        kind=parsed_url.kind if parsed_url.kind != "unknown" else inferred_kind,
                        host=parsed_url.host,
                        port=parsed_url.port,
                        database_name=parsed_url.database_name,
                        raw_locator=res_url.text,
                        status=parsed_url.status,
                        reason=parsed_url.reason,
                        unresolved_placeholders=[],
                        file_id=src.file_id,
                        spans=spans,
                    )
                )
                continue

            raw_host = props_attrib.get("serverName", "")
            raw_port = props_attrib.get("portNumber", "")
            raw_db = props_attrib.get("databaseName", "")

            res_host = resolve_placeholders(raw_host, env_map=env_map, var_map=var_map)
            res_port = resolve_placeholders(raw_port, env_map=env_map, var_map=var_map)
            res_db = resolve_placeholders(raw_db, env_map=env_map, var_map=var_map)
            spans.extend((*res_host.used_spans, *res_port.used_spans, *res_db.used_spans))
            unresolved.extend(
                (
                    *res_host.unresolved_placeholders,
                    *res_port.unresolved_placeholders,
                    *res_db.unresolved_placeholders,
                )
            )
            unresolved = list(dict.fromkeys(unresolved))

            port_val: int | None = None
            if res_port.text.strip() and not res_port.unresolved_placeholders:
                if res_port.text.strip().isdigit():
                    port_val = int(res_port.text.strip())
                else:
                    candidates.append(
                        _LibertyDataSourceCandidate(
                            jndi_name=jndi,
                            ds_id=ds_id,
                            kind=inferred_kind,
                            host=res_host.text.strip().lower() or None,
                            port=None,
                            database_name=res_db.text.strip() or None,
                            raw_locator=raw_jndi or ds_id,
                            status="unsupported",
                            reason="invalid_datasource_port",
                            unresolved_placeholders=[],
                            file_id=src.file_id,
                            spans=spans,
                        )
                    )
                    continue

            if inferred_kind == "unknown":
                if port_val == 50000:
                    inferred_kind = "db2"
                elif port_val == 5432:
                    inferred_kind = "postgresql"

            if unresolved:
                candidates.append(
                    _LibertyDataSourceCandidate(
                        jndi_name=jndi,
                        ds_id=ds_id,
                        kind=inferred_kind,
                        host=(
                            res_host.text.strip().lower()
                            if res_host.text.strip() and not res_host.unresolved_placeholders
                            else None
                        ),
                        port=port_val,
                        database_name=(
                            res_db.text.strip()
                            if res_db.text.strip() and not res_db.unresolved_placeholders
                            else None
                        ),
                        raw_locator=raw_jndi or ds_id,
                        status="unresolved",
                        reason="unresolved_placeholder",
                        unresolved_placeholders=unresolved,
                        file_id=src.file_id,
                        spans=spans,
                    )
                )
                continue

            host_clean = res_host.text.strip().lower() or (
                "embedded" if inferred_kind == "derby" else None
            )
            db_clean = res_db.text.strip() or None
            if port_val is None and inferred_kind in ("db2", "postgresql"):
                port_val = 50000 if inferred_kind == "db2" else 5432

            if not host_clean or not db_clean or inferred_kind == "unknown":
                candidates.append(
                    _LibertyDataSourceCandidate(
                        jndi_name=jndi,
                        ds_id=ds_id,
                        kind=inferred_kind,
                        host=host_clean,
                        port=port_val,
                        database_name=db_clean,
                        raw_locator=raw_jndi or ds_id,
                        status="unresolved",
                        reason="incomplete_datasource_properties",
                        unresolved_placeholders=[],
                        file_id=src.file_id,
                        spans=spans,
                    )
                )
                continue

            candidates.append(
                _LibertyDataSourceCandidate(
                    jndi_name=jndi,
                    ds_id=ds_id,
                    kind=inferred_kind,
                    host=host_clean,
                    port=port_val,
                    database_name=db_clean,
                    raw_locator=raw_jndi or ds_id,
                    status="resolved",
                    reason=None,
                    unresolved_placeholders=[],
                    file_id=src.file_id,
                    spans=spans,
                )
            )
    return candidates


def _parse_persistence_units(
    persistence_files: list[_NormalizedSource],
) -> list[_PersistenceUnitDecl]:
    units: list[_PersistenceUnitDecl] = []
    for src in persistence_files:
        root = parse_xml_elements(src.content)
        if root is None:
            continue
        for pu_el in root.find_all("persistence-unit"):
            u_name = pu_el.attrib.get("name", "").strip() or "default"
            jta = pu_el.child_text("jta-data-source")
            non_jta = pu_el.child_text("non-jta-data-source")
            raw_ds = jta or non_jta
            jndi = _normalize_jndi(raw_ds) if raw_ds else None
            mapping_files = [c.text for c in pu_el.children_named("mapping-file") if c.text]
            listed_classes = {
                c.text.rsplit(".", 1)[-1] for c in pu_el.children_named("class") if c.text
            }
            excl_text = (pu_el.child_text("exclude-unlisted-classes") or "").lower()
            exclude_unlisted = excl_text == "true"

            jdbc_url: str | None = None
            schema_gen_spans: list[SourceSpan] = []
            for props_el in pu_el.children_named("properties"):
                for p_el in props_el.children_named("property"):
                    pname = p_el.attrib.get("name", "").strip()
                    pval = p_el.attrib.get("value", "").strip()
                    if (
                        pname
                        in {
                            "javax.persistence.jdbc.url",
                            "jakarta.persistence.jdbc.url",
                            "hibernate.connection.url",
                        }
                        and pval
                    ):
                        jdbc_url = pval
                    if (
                        pname
                        in {
                            "eclipselink.ddl-generation",
                            "javax.persistence.schema-generation.database.action",
                            "jakarta.persistence.schema-generation.database.action",
                            "hibernate.hbm2ddl.auto",
                        }
                        and pval
                        and pval.lower() not in {"none", "validate"}
                    ):
                        schema_gen_spans.append(
                            make_span(
                                src.repo_id,
                                src.commit_sha,
                                src.path,
                                p_el.start_line,
                                p_el.end_line,
                            )
                        )

            units.append(
                _PersistenceUnitDecl(
                    unit_name=u_name,
                    jndi_name=jndi,
                    jdbc_url=jdbc_url,
                    mapping_files=mapping_files,
                    listed_classes=listed_classes,
                    exclude_unlisted=exclude_unlisted,
                    schema_gen_spans=schema_gen_spans,
                    file_id=src.file_id,
                    span=make_span(
                        src.repo_id, src.commit_sha, src.path, pu_el.start_line, pu_el.end_line
                    ),
                )
            )
    return units


def _apply_orm_xml_mappings(
    orm_files: list[_NormalizedSource],
    parsed_java: ParsedJavaComponent,
) -> None:
    for src in orm_files:
        root = parse_xml_elements(src.content)
        if root is None or root.tag != "entity-mappings":
            continue
        pkg = root.child_text("package") or ""

        def _collect_xml_queries(
            parent: XmlElement, owner_cls: str | None, source: _NormalizedSource = src
        ) -> None:
            for nq in parent.children_named("named-query"):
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
            for nnq in parent.children_named("named-native-query"):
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

        for ent_el in root.children_named("entity"):
            raw_cls = ent_el.attrib.get("class", "").strip()
            if not raw_cls:
                continue
            qname = f"{pkg}.{raw_cls}" if (pkg and "." not in raw_cls) else raw_cls
            cname = qname.rsplit(".", 1)[-1]
            ent_name = ent_el.attrib.get("name", "").strip() or cname
            ent_span = make_span(
                src.repo_id, src.commit_sha, src.path, ent_el.start_line, ent_el.end_line
            )
            tbl_els = ent_el.children_named("table")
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
            for jt_el in ent_el.find_all("join-table") + ent_el.find_all("collection-table"):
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


def _resolve_entity_table(
    entity: JpaEntityMeta,
    entities: dict[str, JpaEntityMeta],
) -> tuple[str, str | None, TableNamingSource]:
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


def _resolve_quarkus_bindings(
    repo_id: str,
    prop_files: list[_NormalizedSource],
    env_map: dict[str, EnvValue],
) -> list[_ResolvedBinding]:
    bindings: list[_ResolvedBinding] = []
    for src in prop_files:
        if src.name not in ("application.properties", "microprofile-config.properties"):
            continue
        entries = parse_key_value_file(src.content, is_env_file=False)
        active = active_properties_map(entries)
        var_map: dict[str, EnvValue] = {
            k: EnvValue(
                value=e.value,
                span=make_span(src.repo_id, src.commit_sha, src.path, e.start_line, e.end_line),
            )
            for k, e in active.items()
        }

        # Group datasource keys by datasource name ("default" or `quarkus.datasource.<name>.*`).
        ds_urls: dict[str, KeyValueEntry] = {}
        ds_kinds: dict[str, KeyValueEntry] = {}
        ds_drivers: dict[str, KeyValueEntry] = {}
        for key, entry in active.items():
            if key in ("quarkus.datasource.url", "quarkus.datasource.jdbc.url"):
                ds_urls["default"] = entry
            elif key == "quarkus.datasource.db-kind":
                ds_kinds["default"] = entry
            elif key == "quarkus.datasource.driver":
                ds_drivers["default"] = entry
            elif key.startswith("quarkus.datasource."):
                rem = key.removeprefix("quarkus.datasource.")
                parts = rem.split(".")
                if len(parts) >= 2 and parts[-1] == "url":
                    if (len(parts) == 2 and parts[0] != "jdbc") or (
                        len(parts) == 3 and parts[1] == "jdbc"
                    ):
                        ds_urls[parts[0].strip('"')] = entry
                elif len(parts) == 2 and parts[1] == "db-kind":
                    ds_kinds[parts[0].strip('"')] = entry
                elif len(parts) == 2 and parts[1] == "driver":
                    ds_drivers[parts[0].strip('"')] = entry

        if not ds_urls:
            continue

        schema_gen_spans: list[SourceSpan] = []
        gen_entry = active.get("quarkus.hibernate-orm.database.generation")
        if gen_entry is not None:
            gen_res = resolve_placeholders(gen_entry.value, env_map=env_map, var_map=var_map)
            if gen_res.text.strip().lower() not in {"", "none", "validate"}:
                schema_gen_spans.append(
                    make_span(
                        src.repo_id,
                        src.commit_sha,
                        src.path,
                        gen_entry.start_line,
                        gen_entry.end_line,
                    )
                )

        seed_scripts: dict[str, SourceSpan] = {}
        load_entry = active.get("quarkus.hibernate-orm.sql-load-script")
        if load_entry is not None:
            load_res = resolve_placeholders(load_entry.value, env_map=env_map, var_map=var_map)
            raw_scripts = load_res.text.strip()
            if raw_scripts and raw_scripts.lower() != "no-file":
                l_span = make_span(
                    src.repo_id,
                    src.commit_sha,
                    src.path,
                    load_entry.start_line,
                    load_entry.end_line,
                )
                for s_part in raw_scripts.split(","):
                    if s_part.strip():
                        seed_scripts[s_part.strip()] = l_span
        elif schema_gen_spans:
            # Quarkus loads import.sql automatically when database.generation creates schema.
            seed_scripts["import.sql"] = schema_gen_spans[0]

        for ds_name, url_entry in sorted(ds_urls.items()):
            url_span = make_span(
                src.repo_id, src.commit_sha, src.path, url_entry.start_line, url_entry.end_line
            )
            spans = [url_span]
            if ds_name in ds_kinds:
                ke = ds_kinds[ds_name]
                spans.append(
                    make_span(src.repo_id, src.commit_sha, src.path, ke.start_line, ke.end_line)
                )
            if ds_name in ds_drivers:
                de = ds_drivers[ds_name]
                spans.append(
                    make_span(src.repo_id, src.commit_sha, src.path, de.start_line, de.end_line)
                )

            res_url = resolve_placeholders(url_entry.value, env_map=env_map, var_map=var_map)
            spans.extend(res_url.used_spans)
            if res_url.unresolved_placeholders:
                bindings.append(
                    _ResolvedBinding(
                        repo_id=repo_id,
                        binding_name=ds_name,
                        datastore_key=f"unresolved:{repo_id}:{ds_name}",
                        kind="unknown",
                        host=None,
                        port=None,
                        database_name=None,
                        canonical_database_name=None,
                        container_name=None,
                        resolution_status="unresolved",
                        resolution_reason="unresolved_placeholder",
                        jndi_name=None,
                        persistence_unit=ds_name,
                        raw_locator=url_entry.value,
                        unresolved_placeholders=list(res_url.unresolved_placeholders),
                        file_ids={src.file_id},
                        spans=spans,
                        schema_gen_spans=schema_gen_spans if ds_name == "default" else [],
                        seed_script_names=seed_scripts if ds_name == "default" else {},
                    )
                )
                continue

            parsed_url = parse_jdbc_url(res_url.text)
            if (
                parsed_url.status != "resolved"
                or not parsed_url.host
                or not parsed_url.database_name
            ):
                bindings.append(
                    _ResolvedBinding(
                        repo_id=repo_id,
                        binding_name=ds_name,
                        datastore_key=f"unsupported:{repo_id}:{ds_name}",
                        kind=parsed_url.kind,
                        host=parsed_url.host,
                        port=parsed_url.port,
                        database_name=parsed_url.database_name,
                        canonical_database_name=(
                            parsed_url.database_name.lower() if parsed_url.database_name else None
                        ),
                        container_name=None,
                        resolution_status="unsupported",
                        resolution_reason=parsed_url.reason or "unsupported_datasource_url",
                        jndi_name=None,
                        persistence_unit=ds_name,
                        raw_locator=res_url.text,
                        unresolved_placeholders=[],
                        file_ids={src.file_id},
                        spans=spans,
                        schema_gen_spans=schema_gen_spans if ds_name == "default" else [],
                        seed_script_names=seed_scripts if ds_name == "default" else {},
                    )
                )
                continue

            canon_db = parsed_url.database_name.lower()
            ds_key = f"{parsed_url.kind}:{parsed_url.host}:{canon_db}"
            bindings.append(
                _ResolvedBinding(
                    repo_id=repo_id,
                    binding_name=ds_name,
                    datastore_key=ds_key,
                    kind=parsed_url.kind,
                    host=parsed_url.host,
                    port=parsed_url.port,
                    database_name=parsed_url.database_name,
                    canonical_database_name=canon_db,
                    container_name=None,
                    resolution_status="resolved",
                    resolution_reason=None,
                    jndi_name=None,
                    persistence_unit=ds_name,
                    raw_locator=res_url.text,
                    unresolved_placeholders=[],
                    file_ids={src.file_id},
                    spans=spans,
                    schema_gen_spans=schema_gen_spans if ds_name == "default" else [],
                    seed_script_names=seed_scripts if ds_name == "default" else {},
                )
            )
    return bindings


def _resolve_liberty_jpa_bindings(
    repo_id: str,
    pu_decls: list[_PersistenceUnitDecl],
    liberty_ds: list[_LibertyDataSourceCandidate],
) -> list[_ResolvedBinding]:
    bindings: list[_ResolvedBinding] = []
    by_jndi: dict[str, list[_LibertyDataSourceCandidate]] = defaultdict(list)
    for cand in liberty_ds:
        by_jndi[cand.jndi_name].append(cand)

    if pu_decls:
        for pu in pu_decls:
            if pu.jndi_name:
                matches = by_jndi.get(pu.jndi_name, [])
                if not matches:
                    bindings.append(
                        _ResolvedBinding(
                            repo_id=repo_id,
                            binding_name=pu.unit_name,
                            datastore_key=f"unresolved:{repo_id}:{pu.jndi_name}",
                            kind="unknown",
                            host=None,
                            port=None,
                            database_name=None,
                            canonical_database_name=None,
                            container_name=None,
                            resolution_status="unresolved",
                            resolution_reason="unconfigured_jndi",
                            jndi_name=pu.jndi_name,
                            persistence_unit=pu.unit_name,
                            raw_locator=pu.jndi_name,
                            unresolved_placeholders=[],
                            file_ids={pu.file_id},
                            spans=[pu.span],
                            listed_classes=set(pu.listed_classes),
                            exclude_unlisted_classes=pu.exclude_unlisted,
                            schema_gen_spans=list(pu.schema_gen_spans),
                        )
                    )
                    continue

                # Check if multiple active <dataSource> definitions disagree.
                distinct_targets = {
                    (
                        m.status,
                        m.kind,
                        m.host,
                        (m.database_name or "").lower() or None,
                        tuple(m.unresolved_placeholders),
                    )
                    for m in matches
                }
                if len(distinct_targets) > 1:
                    all_spans = [pu.span, *(sp for m in matches for sp in m.spans)]
                    all_fids = {pu.file_id, *(m.file_id for m in matches)}
                    bindings.append(
                        _ResolvedBinding(
                            repo_id=repo_id,
                            binding_name=pu.unit_name,
                            datastore_key=f"ambiguous:{repo_id}:{pu.jndi_name}",
                            kind="unknown",
                            host=None,
                            port=None,
                            database_name=None,
                            canonical_database_name=None,
                            container_name=None,
                            resolution_status="ambiguous",
                            resolution_reason="conflicting_datasources",
                            jndi_name=pu.jndi_name,
                            persistence_unit=pu.unit_name,
                            raw_locator=pu.jndi_name,
                            unresolved_placeholders=[],
                            file_ids=all_fids,
                            spans=all_spans,
                            listed_classes=set(pu.listed_classes),
                            exclude_unlisted_classes=pu.exclude_unlisted,
                            schema_gen_spans=list(pu.schema_gen_spans),
                        )
                    )
                    continue

                chosen = matches[0]
                canon_db = chosen.database_name.lower() if chosen.database_name else None
                if chosen.status == "resolved" and chosen.host and canon_db:
                    ds_key = f"{chosen.kind}:{chosen.host}:{canon_db}"
                else:
                    ds_key = f"{chosen.status}:{repo_id}:{pu.jndi_name}"
                bindings.append(
                    _ResolvedBinding(
                        repo_id=repo_id,
                        binding_name=pu.unit_name,
                        datastore_key=ds_key,
                        kind=chosen.kind,
                        host=chosen.host,
                        port=chosen.port,
                        database_name=chosen.database_name,
                        canonical_database_name=canon_db,
                        container_name=None,
                        resolution_status=chosen.status,
                        resolution_reason=chosen.reason,
                        jndi_name=pu.jndi_name,
                        persistence_unit=pu.unit_name,
                        raw_locator=chosen.raw_locator,
                        unresolved_placeholders=list(chosen.unresolved_placeholders),
                        file_ids={pu.file_id, chosen.file_id},
                        spans=[pu.span, *chosen.spans],
                        listed_classes=set(pu.listed_classes),
                        exclude_unlisted_classes=pu.exclude_unlisted,
                        schema_gen_spans=list(pu.schema_gen_spans),
                    )
                )
            elif pu.jdbc_url:
                parsed_url = parse_jdbc_url(pu.jdbc_url)
                if parsed_url.status == "resolved" and parsed_url.host and parsed_url.database_name:
                    canon_db = parsed_url.database_name.lower()
                    bindings.append(
                        _ResolvedBinding(
                            repo_id=repo_id,
                            binding_name=pu.unit_name,
                            datastore_key=f"{parsed_url.kind}:{parsed_url.host}:{canon_db}",
                            kind=parsed_url.kind,
                            host=parsed_url.host,
                            port=parsed_url.port,
                            database_name=parsed_url.database_name,
                            canonical_database_name=canon_db,
                            container_name=None,
                            resolution_status="resolved",
                            resolution_reason=None,
                            jndi_name=None,
                            persistence_unit=pu.unit_name,
                            raw_locator=pu.jdbc_url,
                            unresolved_placeholders=[],
                            file_ids={pu.file_id},
                            spans=[pu.span],
                            listed_classes=set(pu.listed_classes),
                            exclude_unlisted_classes=pu.exclude_unlisted,
                            schema_gen_spans=list(pu.schema_gen_spans),
                        )
                    )
                else:
                    bindings.append(
                        _ResolvedBinding(
                            repo_id=repo_id,
                            binding_name=pu.unit_name,
                            datastore_key=f"unsupported:{repo_id}:{pu.unit_name}",
                            kind=parsed_url.kind,
                            host=parsed_url.host,
                            port=parsed_url.port,
                            database_name=parsed_url.database_name,
                            canonical_database_name=None,
                            container_name=None,
                            resolution_status="unsupported",
                            resolution_reason=parsed_url.reason or "unsupported_datasource_url",
                            jndi_name=None,
                            persistence_unit=pu.unit_name,
                            raw_locator=pu.jdbc_url,
                            unresolved_placeholders=[],
                            file_ids={pu.file_id},
                            spans=[pu.span],
                            listed_classes=set(pu.listed_classes),
                            exclude_unlisted_classes=pu.exclude_unlisted,
                            schema_gen_spans=list(pu.schema_gen_spans),
                        )
                    )
            else:
                bindings.append(
                    _ResolvedBinding(
                        repo_id=repo_id,
                        binding_name=pu.unit_name,
                        datastore_key=f"unresolved:{repo_id}:{pu.unit_name}",
                        kind="unknown",
                        host=None,
                        port=None,
                        database_name=None,
                        canonical_database_name=None,
                        container_name=None,
                        resolution_status="unresolved",
                        resolution_reason="missing_datasource_reference",
                        jndi_name=None,
                        persistence_unit=pu.unit_name,
                        raw_locator=None,
                        unresolved_placeholders=[],
                        file_ids={pu.file_id},
                        spans=[pu.span],
                        listed_classes=set(pu.listed_classes),
                        exclude_unlisted_classes=pu.exclude_unlisted,
                        schema_gen_spans=list(pu.schema_gen_spans),
                    )
                )
        return bindings

    # Direct <dataSource> in server.xml without persistence.xml (for example, raw JDBC).
    for jndi, matches in sorted(by_jndi.items()):
        distinct_targets = {
            (
                m.status,
                m.kind,
                m.host,
                (m.database_name or "").lower() or None,
                tuple(m.unresolved_placeholders),
            )
            for m in matches
        }
        if len(distinct_targets) > 1:
            bindings.append(
                _ResolvedBinding(
                    repo_id=repo_id,
                    binding_name=jndi,
                    datastore_key=f"ambiguous:{repo_id}:{jndi}",
                    kind="unknown",
                    host=None,
                    port=None,
                    database_name=None,
                    canonical_database_name=None,
                    container_name=None,
                    resolution_status="ambiguous",
                    resolution_reason="conflicting_datasources",
                    jndi_name=jndi,
                    persistence_unit=None,
                    raw_locator=jndi,
                    unresolved_placeholders=[],
                    file_ids={m.file_id for m in matches},
                    spans=[sp for m in matches for sp in m.spans],
                )
            )
            continue
        chosen = matches[0]
        canon_db = chosen.database_name.lower() if chosen.database_name else None
        ds_key = (
            f"{chosen.kind}:{chosen.host}:{canon_db}"
            if chosen.status == "resolved" and chosen.host and canon_db
            else f"{chosen.status}:{repo_id}:{jndi}"
        )
        bindings.append(
            _ResolvedBinding(
                repo_id=repo_id,
                binding_name=jndi,
                datastore_key=ds_key,
                kind=chosen.kind,
                host=chosen.host,
                port=chosen.port,
                database_name=chosen.database_name,
                canonical_database_name=canon_db,
                container_name=None,
                resolution_status=chosen.status,
                resolution_reason=chosen.reason,
                jndi_name=jndi,
                persistence_unit=None,
                raw_locator=chosen.raw_locator,
                unresolved_placeholders=list(chosen.unresolved_placeholders),
                file_ids={chosen.file_id},
                spans=list(chosen.spans),
            )
        )
    return bindings


_DOCKER_ENV_DB_RE = re.compile(
    r"^\s*ENV\s+(DBNAME|POSTGRES_DB|MYSQL_DATABASE)\s*[=\s]\s*([^\s#]+)", re.IGNORECASE
)
_SHELL_DB2_CONNECT_RE = re.compile(r"\bdb2\s+connect\s+to\s+([A-Za-z0-9_]+)", re.IGNORECASE)


def _infer_sql_component_binding(
    repo_id: str,
    comp_files: list[_NormalizedSource],
    sql_connected_dbs: list[tuple[str, SourceSpan]],
) -> _ResolvedBinding | None:
    """Infer datastore identity for a standalone DDL/seed component (e.g. legacy-example-db2)."""
    kind: str | None = None
    db_name: str | None = None
    spans: list[SourceSpan] = []
    file_ids: set[str] = set()

    for src in comp_files:
        if src.language == "dockerfile" or src.name.startswith("Dockerfile"):
            for idx, line in enumerate(source_lines(src.content), start=1):
                low = line.lower()
                if low.lstrip().startswith("from "):
                    if "db2" in low:
                        kind = kind or "db2"
                        spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                        file_ids.add(src.file_id)
                    elif "postgres" in low:
                        kind = kind or "postgresql"
                        spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                        file_ids.add(src.file_id)
                if m := _DOCKER_ENV_DB_RE.match(line):
                    var_name = m.group(1).upper()
                    val = m.group(2).strip("\"'")
                    if var_name == "DBNAME":
                        kind = kind or "db2"
                    elif var_name == "POSTGRES_DB":
                        kind = kind or "postgresql"
                    elif var_name == "MYSQL_DATABASE":
                        kind = kind or "mysql"
                    db_name = db_name or val
                    spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                    file_ids.add(src.file_id)
        elif src.language == "shell" or src.path.endswith(".sh"):
            for idx, line in enumerate(source_lines(src.content), start=1):
                if m := _SHELL_DB2_CONNECT_RE.search(line):
                    kind = kind or "db2"
                    db_name = db_name or m.group(1)
                    spans.append(make_span(src.repo_id, src.commit_sha, src.path, idx, idx))
                    file_ids.add(src.file_id)

    for conn_db, conn_span in sql_connected_dbs:
        kind = kind or "db2"
        db_name = db_name or conn_db
        spans.append(conn_span)

    if kind and db_name:
        canon_db = db_name.lower()
        return _ResolvedBinding(
            repo_id=repo_id,
            binding_name=canon_db,
            datastore_key=f"{kind}:unspecified:{canon_db}",
            kind=kind,
            host=None,
            port=None,
            database_name=db_name,
            canonical_database_name=canon_db,
            container_name=None,
            resolution_status="resolved",
            resolution_reason=None,
            jndi_name=None,
            persistence_unit=None,
            raw_locator=db_name,
            unresolved_placeholders=[],
            file_ids=file_ids,
            spans=spans,
        )
    return None


@dataclass
class _TableAccumulator:
    datastore_key: str
    canonical_name: str
    name: str
    schema_name: str | None
    naming_source: TableNamingSource
    resolution_status: DatastoreResolutionStatus
    entity_names: set[str] = field(default_factory=set)
    spans: list[SourceSpan] = field(default_factory=list)

    def update(
        self,
        *,
        name: str,
        schema_name: str | None,
        naming_source: TableNamingSource,
        entity_name: str | None,
        spans: Iterable[SourceSpan],
    ) -> None:
        if _NAMING_PRIORITY[naming_source] > _NAMING_PRIORITY[self.naming_source]:
            self.name = name
            self.naming_source = naming_source
        if schema_name and not self.schema_name:
            self.schema_name = schema_name
        if entity_name:
            self.entity_names.add(entity_name)
        self.spans.extend(spans)


def extract_database_access(
    *,
    snapshot_id: str,
    sources: Sequence[SourceFile | Mapping[str, Any]],
    entities: Mapping[str, EntityFact] | None = None,
    active_compose_paths: Sequence[str] | None = None,
) -> DatabaseAccessGraph:
    """Extract, classify, and resolve database mappings, queries, operations, and datastores."""
    clean_snapshot_id = snapshot_id.strip()
    if not clean_snapshot_id:
        raise ValueError("snapshot_id must not be blank")

    norm_sources = _normalize_sources(clean_snapshot_id, sources)
    symbol_matcher = _SymbolMatcher(entities or {})
    allowed_compose = (
        {normalize_path(p) for p in active_compose_paths}
        if active_compose_paths is not None
        else None
    )

    # 1. Parse any active Docker Compose services present in the loaded sources.
    compose_services: list[ComposeDatastoreService] = []
    for src in norm_sources:
        if "docker-compose" in src.name and src.name.endswith((".yml", ".yaml")):
            if allowed_compose is not None and src.path not in allowed_compose:
                continue
            compose_services.extend(
                parse_compose_datastores(
                    src.content,
                    repo_id=src.repo_id,
                    commit_sha=src.commit_sha,
                    path=src.path,
                )
            )

    compose_by_host: dict[str, list[ComposeDatastoreService]] = defaultdict(list)
    for svc in compose_services:
        compose_by_host[svc.container_name.lower()].append(svc)
        if svc.service_name.lower() != svc.container_name.lower():
            compose_by_host[svc.service_name.lower()].append(svc)

    # 2. Group files by component repository and parse component configs + Java/SQL.
    by_repo: dict[str, list[_NormalizedSource]] = defaultdict(list)
    for src in norm_sources:
        by_repo[src.repo_id].append(src)

    repo_bindings: dict[str, list[_ResolvedBinding]] = {}
    repo_java: dict[str, ParsedJavaComponent] = {}
    repo_sql_files: dict[str, list[_NormalizedSource]] = {}
    repo_sql_Parsed: dict[tuple[str, str], list[tuple[Any, SourceSpan]]] = {}

    for repo_id, comp_files in sorted(by_repo.items()):
        env_map: dict[str, EnvValue] = {}
        bootstrap_vars: dict[str, EnvValue] = {}
        prop_files: list[_NormalizedSource] = []
        server_xml_files: list[_NormalizedSource] = []
        persistence_xml_files: list[_NormalizedSource] = []
        orm_xml_files: list[_NormalizedSource] = []
        java_inputs: list[tuple[str, str, str, str]] = []
        sql_files: list[_NormalizedSource] = []

        for src in comp_files:
            if src.name.endswith(".env") or src.language == "env":
                for entry in parse_key_value_file(src.content, is_env_file=True):
                    env_map[entry.key] = EnvValue(
                        value=entry.value,
                        span=make_span(
                            src.repo_id, src.commit_sha, src.path, entry.start_line, entry.end_line
                        ),
                    )
            elif src.name == "bootstrap.properties":
                for entry in parse_key_value_file(src.content, is_env_file=False):
                    bootstrap_vars[entry.key] = EnvValue(
                        value=entry.value,
                        span=make_span(
                            src.repo_id, src.commit_sha, src.path, entry.start_line, entry.end_line
                        ),
                    )
            elif src.name.endswith(".properties") or src.language == "properties":
                prop_files.append(src)
            elif src.name == "server.xml":
                server_xml_files.append(src)
            elif src.name == "persistence.xml":
                persistence_xml_files.append(src)
            elif src.name.endswith("orm.xml") or src.path.endswith(".orm.xml"):
                orm_xml_files.append(src)
            elif src.language == "java" or src.path.endswith(".java"):
                java_inputs.append((src.repo_id, src.commit_sha, src.path, src.content))
            elif src.language == "sql" or src.path.endswith(".sql"):
                sql_files.append(src)

        parsed_java = (
            parse_java_database_facts(java_inputs) if java_inputs else ParsedJavaComponent()
        )
        pu_decls = _parse_persistence_units(persistence_xml_files)

        # Include any custom <mapping-file> XMLs referenced by persistence.xml.
        referenced_mapping_names = {
            PurePosixPath(mf).name for pu in pu_decls for mf in pu.mapping_files
        }
        if referenced_mapping_names:
            seen_orm_paths = {s.path for s in orm_xml_files}
            for src in comp_files:
                if (
                    src.name in referenced_mapping_names
                    and src.path not in seen_orm_paths
                    and src.name != "persistence.xml"
                ):
                    orm_xml_files.append(src)
        _apply_orm_xml_mappings(orm_xml_files, parsed_java)
        repo_java[repo_id] = parsed_java
        repo_sql_files[repo_id] = sql_files

        # Pre-parse SQL scripts to capture `CONNECT TO <db>` / `CREATE DATABASE <db>` hints.
        sql_connected_dbs: list[tuple[str, SourceSpan]] = []
        for s_src in sql_files:
            stmt_list: list[tuple[Any, SourceSpan]] = []
            for stmt_text, st_line, en_line in split_sql_statements_with_lines(s_src.content):
                analyzed = analyze_sql_statement(stmt_text, is_script_file=True)
                if analyzed is None:
                    continue
                st_span = make_span(s_src.repo_id, s_src.commit_sha, s_src.path, st_line, en_line)
                stmt_list.append((analyzed, st_span))
                if analyzed.connected_database:
                    sql_connected_dbs.append((analyzed.connected_database, st_span))
            repo_sql_Parsed[(repo_id, s_src.path)] = stmt_list

        liberty_cands = _parse_liberty_datasources(server_xml_files, env_map, bootstrap_vars)
        comp_bindings: list[_ResolvedBinding] = []
        comp_bindings.extend(_resolve_quarkus_bindings(repo_id, prop_files, env_map))
        comp_bindings.extend(_resolve_liberty_jpa_bindings(repo_id, pu_decls, liberty_cands))

        # Standalone database DDL/seed component (no application JPA/Quarkus config).
        if (
            not comp_bindings
            and not pu_decls
            and not parsed_java.entities
            and not parsed_java.operations
            and (sql_files or sql_connected_dbs)
        ):
            inferred_sql_binding = _infer_sql_component_binding(
                repo_id, comp_files, sql_connected_dbs
            )
            if inferred_sql_binding is not None:
                comp_bindings.append(inferred_sql_binding)

        # Java persistence usage or SQL statements with zero datasource configuration at all.
        has_sql_ops = any(
            bool(analyzed.tables)
            for s_src in sql_files
            for analyzed, _ in repo_sql_Parsed.get((repo_id, s_src.path), ())
        )
        if not comp_bindings and (parsed_java.entities or parsed_java.operations or has_sql_ops):
            anchor_file = comp_files[0]
            comp_bindings.append(
                _ResolvedBinding(
                    repo_id=repo_id,
                    binding_name="unconfigured",
                    datastore_key=f"unresolved:{repo_id}:unconfigured",
                    kind="unknown",
                    host=None,
                    port=None,
                    database_name=None,
                    canonical_database_name=None,
                    container_name=None,
                    resolution_status="unresolved",
                    resolution_reason="missing_datastore_configuration",
                    jndi_name=None,
                    persistence_unit=None,
                    raw_locator=None,
                    unresolved_placeholders=[],
                    file_ids={anchor_file.file_id},
                    spans=[
                        make_span(
                            anchor_file.repo_id, anchor_file.commit_sha, anchor_file.path, 1, 1
                        )
                    ],
                )
            )

        repo_bindings[repo_id] = comp_bindings

    # 3. Reconcile hostnames against active Docker Compose services, and reconcile hostless SQL
    #    components (such as `legacy-example-db2`) against unique matching (kind, db) datastores.
    for bindings in repo_bindings.values():
        for b in bindings:
            if b.resolution_status == "resolved" and b.host:
                matched_svcs = compose_by_host.get(b.host, [])
                if matched_svcs:
                    distinct_containers = {
                        (s.container_name.lower(), s.kind, (s.database_name or "").lower() or None)
                        for s in matched_svcs
                    }
                    if len(distinct_containers) > 1:
                        b.resolution_status = "ambiguous"
                        b.resolution_reason = "ambiguous_compose_container"
                        b.datastore_key = f"ambiguous:{b.repo_id}:{b.binding_name}"
                        b.spans.extend(s.span for s in matched_svcs)
                    else:
                        svc = matched_svcs[0]
                        b.container_name = svc.container_name
                        b.spans.append(svc.span)

    # Collect known host-qualified datastores from app bindings + compose datastore services.
    known_host_datastores: dict[
        tuple[str, str], set[tuple[str, int | None, str | None, SourceSpan | None]]
    ] = defaultdict(set)
    for bindings in repo_bindings.values():
        for b in bindings:
            if b.resolution_status == "resolved" and b.host and b.canonical_database_name:
                known_host_datastores[(b.kind, b.canonical_database_name)].add(
                    (b.host, b.port, b.container_name, None)
                )
    for svc in compose_services:
        if svc.kind and svc.database_name:
            known_host_datastores[(svc.kind, svc.database_name.lower())].add(
                (
                    svc.container_name.lower(),
                    svc.ports[0] if svc.ports else None,
                    svc.container_name,
                    svc.span,
                )
            )

    for bindings in repo_bindings.values():
        for b in bindings:
            if b.resolution_status == "resolved" and b.host is None and b.canonical_database_name:
                candidates = known_host_datastores.get((b.kind, b.canonical_database_name), set())
                distinct_hosts = {h for h, _, _, _ in candidates}
                if len(distinct_hosts) == 1:
                    host, port, cname, c_span = sorted(
                        candidates, key=lambda item: (item[0], item[1] or 0, item[2] or "")
                    )[0]
                    b.host = host
                    b.port = b.port or port
                    b.container_name = b.container_name or cname
                    b.datastore_key = f"{b.kind}:{host}:{b.canonical_database_name}"
                    if c_span is not None:
                        b.spans.append(c_span)
                elif len(distinct_hosts) > 1:
                    b.resolution_status = "ambiguous"
                    b.resolution_reason = "ambiguous_datastore_host"
                    b.datastore_key = f"ambiguous:{b.repo_id}:{b.binding_name}"

    # 4. Build merged DatastoreContext records keyed by datastore_key.
    datastore_accum: dict[str, dict[str, Any]] = {}
    for repo_id, bindings in sorted(repo_bindings.items()):
        for b in bindings:
            ds_id = _sha256_json([clean_snapshot_id, "Datastore", b.datastore_key])
            acc = datastore_accum.get(b.datastore_key)
            if acc is None:
                datastore_accum[b.datastore_key] = {
                    "datastore_id": ds_id,
                    "datastore_key": b.datastore_key,
                    "kind": b.kind,
                    "host": b.host,
                    "port": b.port,
                    "database_name": b.database_name,
                    "canonical_database_name": b.canonical_database_name,
                    "container_name": b.container_name,
                    "repo_id": repo_id if b.resolution_status != "resolved" else None,
                    "resolution_status": b.resolution_status,
                    "resolution_reason": b.resolution_reason,
                    "raw_locator": b.raw_locator,
                    "unresolved_placeholders": set(b.unresolved_placeholders),
                    "spans": list(b.spans),
                }
            else:
                acc["port"] = acc["port"] or b.port
                acc["container_name"] = acc["container_name"] or b.container_name
                if acc["database_name"] is None and b.database_name is not None:
                    acc["database_name"] = b.database_name
                acc["unresolved_placeholders"].update(b.unresolved_placeholders)
                acc["spans"].extend(b.spans)

    # 5. Build DatastoreBindingContext, TableContext accumulators, and DatabaseAccessFacts.
    binding_records: list[DatastoreBindingContext] = []
    table_accum: dict[tuple[str, str], _TableAccumulator] = {}
    raw_accesses: list[dict[str, Any]] = []

    def _register_table(
        binding: _ResolvedBinding,
        *,
        table_name: str,
        schema_name: str | None,
        naming_source: TableNamingSource,
        entity_name: str | None,
        spans: Sequence[SourceSpan],
    ) -> tuple[str, str]:
        canon = table_name.lower()
        key = (binding.datastore_key, canon)
        acc = table_accum.get(key)
        if acc is None:
            table_accum[key] = _TableAccumulator(
                datastore_key=binding.datastore_key,
                canonical_name=canon,
                name=table_name,
                schema_name=schema_name,
                naming_source=naming_source,
                resolution_status=binding.resolution_status,
                entity_names={entity_name} if entity_name else set(),
                spans=list(spans),
            )
        else:
            acc.update(
                name=table_name,
                schema_name=schema_name,
                naming_source=naming_source,
                entity_name=entity_name,
                spans=spans,
            )
        t_id = _sha256_json([clean_snapshot_id, "Table", binding.datastore_key, canon])
        return t_id, f"{binding.datastore_key}:{canon}"

    def _select_binding_for_java(
        repo_id: str,
        bindings: list[_ResolvedBinding],
        *,
        pu_hint: str | None = None,
        entity_class: str | None = None,
        fallback_span: SourceSpan,
    ) -> _ResolvedBinding:
        if len(bindings) == 1:
            return bindings[0]
        if pu_hint:
            exact = [
                b for b in bindings if b.persistence_unit == pu_hint or b.binding_name == pu_hint
            ]
            if len(exact) == 1:
                return exact[0]
        if entity_class:
            exclusive = [
                b
                for b in bindings
                if entity_class in b.listed_classes and b.exclude_unlisted_classes
            ]
            if len(exclusive) == 1:
                return exclusive[0]
            listed = [b for b in bindings if entity_class in b.listed_classes]
            if len(listed) == 1:
                return listed[0]
        distinct_ds = {b.datastore_key for b in bindings}
        if len(distinct_ds) == 1:
            return bindings[0]

        amb_key = f"ambiguous:{repo_id}:persistence-unit"
        all_spans = [sp for b in bindings for sp in b.spans] or [fallback_span]
        amb_binding = _ResolvedBinding(
            repo_id=repo_id,
            binding_name="ambiguous-persistence-unit",
            datastore_key=amb_key,
            kind="unknown",
            host=None,
            port=None,
            database_name=None,
            canonical_database_name=None,
            container_name=None,
            resolution_status="ambiguous",
            resolution_reason="ambiguous_persistence_unit",
            jndi_name=None,
            persistence_unit=pu_hint,
            raw_locator=pu_hint,
            unresolved_placeholders=[],
            file_ids={fid for b in bindings for fid in b.file_ids},
            spans=all_spans,
        )
        if amb_key not in datastore_accum:
            datastore_accum[amb_key] = {
                "datastore_id": _sha256_json([clean_snapshot_id, "Datastore", amb_key]),
                "datastore_key": amb_key,
                "kind": "unknown",
                "host": None,
                "port": None,
                "database_name": None,
                "canonical_database_name": None,
                "container_name": None,
                "repo_id": repo_id,
                "resolution_status": "ambiguous",
                "resolution_reason": "ambiguous_persistence_unit",
                "raw_locator": pu_hint,
                "unresolved_placeholders": set(),
                "spans": list(all_spans),
            }
        return amb_binding

    def _add_access(
        *,
        repo_id: str,
        binding: _ResolvedBinding,
        access_kind: DatabaseAccessKind,
        operation: str,
        source_span: SourceSpan,
        extra_spans: Sequence[SourceSpan] = (),
        table_id: str | None = None,
        table_key: str | None = None,
        symbol_observation_id: str | None = None,
        file_id: str | None = None,
        query_name: str | None = None,
        entity_name: str | None = None,
    ) -> None:
        ds_id = datastore_accum[binding.datastore_key]["datastore_id"]
        effective_file_id = file_id or compute_file_id(
            clean_snapshot_id, source_span.repo_id, source_span.path
        )
        raw_accesses.append(
            {
                "repo_id": repo_id,
                "access_kind": access_kind,
                "operation": operation,
                "resolution_status": binding.resolution_status,
                "resolution_reason": binding.resolution_reason,
                "datastore_id": ds_id,
                "datastore_key": binding.datastore_key,
                "table_id": table_id,
                "table_key": table_key,
                "symbol_observation_id": symbol_observation_id,
                "file_id": effective_file_id,
                "query_name": query_name,
                "entity_name": entity_name,
                "source_span": source_span,
                "evidence_spans": [source_span, *extra_spans, *binding.spans],
            }
        )

    for repo_id, comp_bindings in sorted(repo_bindings.items()):
        parsed_java = repo_java[repo_id]
        sql_files = repo_sql_files[repo_id]

        for b in comp_bindings:
            ds_id = datastore_accum[b.datastore_key]["datastore_id"]
            ev_spans, ev_ids, ev_locs = _evidence_lists(b.spans)
            rec_id = _sha256_json(
                [clean_snapshot_id, "DatastoreBinding", repo_id, b.binding_name, b.datastore_key]
            )
            binding_records.append(
                DatastoreBindingContext(
                    record_id=rec_id,
                    repo_id=repo_id,
                    datastore_id=ds_id,
                    datastore_key=b.datastore_key,
                    binding_name=b.binding_name,
                    jndi_name=b.jndi_name,
                    persistence_unit=b.persistence_unit,
                    resolution_status=b.resolution_status,
                    resolution_reason=b.resolution_reason,
                    raw_locator=b.raw_locator,
                    unresolved_placeholders=sorted(set(b.unresolved_placeholders)),
                    file_ids=sorted(b.file_ids),
                    evidence_spans=ev_spans,
                    evidence_ids=ev_ids,
                    evidence_locators=ev_locs,
                )
            )

        # 5A. JPA Entity -> Table mappings (`mapping_only` — never interpreted as read/write!)
        unique_entities = {ent.class_name: ent for ent in parsed_java.entities.values()}
        entity_tables: dict[str, tuple[str, str, _ResolvedBinding, SourceSpan]] = {}
        for cname, ent in sorted(unique_entities.items()):
            b = _select_binding_for_java(
                repo_id, comp_bindings, entity_class=cname, fallback_span=ent.span
            )
            t_name, t_schema, t_source = _resolve_entity_table(ent, parsed_java.entities)
            t_id, t_key = _register_table(
                b,
                table_name=t_name,
                schema_name=t_schema,
                naming_source=t_source,
                entity_name=cname,
                spans=[ent.span],
            )
            entity_tables[cname] = (t_id, t_key, b, ent.span)
            if ent.entity_name != cname:
                entity_tables[ent.entity_name] = (t_id, t_key, b, ent.span)

            ent_obs_id = symbol_matcher.match_class(
                ent.span.repo_id, ent.span.path, cname, ent.span
            )
            _add_access(
                repo_id=repo_id,
                binding=b,
                access_kind="mapping_only",
                operation="entity_mapping",
                source_span=ent.span,
                table_id=t_id,
                table_key=t_key,
                symbol_observation_id=ent_obs_id,
                entity_name=cname,
            )
            for jt_name, jt_span in ent.join_tables:
                jt_id, jt_key = _register_table(
                    b,
                    table_name=jt_name,
                    schema_name=t_schema,
                    naming_source="explicit",
                    entity_name=cname,
                    spans=[jt_span],
                )
                _add_access(
                    repo_id=repo_id,
                    binding=b,
                    access_kind="mapping_only",
                    operation="join_table_mapping",
                    source_span=jt_span,
                    extra_spans=[ent.span],
                    table_id=jt_id,
                    table_key=jt_key,
                    symbol_observation_id=ent_obs_id,
                    entity_name=cname,
                )
            for st_name, st_span in ent.secondary_tables:
                st_id, st_key = _register_table(
                    b,
                    table_name=st_name,
                    schema_name=t_schema,
                    naming_source="explicit",
                    entity_name=cname,
                    spans=[st_span],
                )
                _add_access(
                    repo_id=repo_id,
                    binding=b,
                    access_kind="mapping_only",
                    operation="secondary_table_mapping",
                    source_span=st_span,
                    extra_spans=[ent.span],
                    table_id=st_id,
                    table_key=st_key,
                    symbol_observation_id=ent_obs_id,
                    entity_name=cname,
                )

        # 5B. Schema generation initialization settings (`drop-and-create`, `ddl-generation`, etc.)
        for b in comp_bindings:
            for sg_span in b.schema_gen_spans:
                mapped_for_binding = [
                    (tid, tkey, cname, espan)
                    for cname in sorted(unique_entities)
                    for tid, tkey, eb, espan in [entity_tables[cname]]
                    if eb.datastore_key == b.datastore_key
                ]
                if mapped_for_binding:
                    for tid, tkey, cname, espan in mapped_for_binding:
                        _add_access(
                            repo_id=repo_id,
                            binding=b,
                            access_kind="init",
                            operation="schema_generation",
                            source_span=sg_span,
                            extra_spans=[espan],
                            table_id=tid,
                            table_key=tkey,
                            entity_name=cname,
                        )
                else:
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind="init",
                        operation="schema_generation",
                        source_span=sg_span,
                    )

        # 5C. SQL DDL & seed files (`createOrderDB.sql`, `orderdb-data.sql`, `import.sql`, etc.)
        for s_src in sql_files:
            # Match `sql-load-script` binding if explicitly configured, else primary binding.
            seed_extra_spans: list[SourceSpan] = []
            chosen_sql_binding: _ResolvedBinding | None = None
            for b in comp_bindings:
                for script_ref, prop_span in b.seed_script_names.items():
                    if (
                        s_src.path.endswith(normalize_path(script_ref))
                        or s_src.name == PurePosixPath(script_ref).name
                    ):
                        chosen_sql_binding = b
                        seed_extra_spans.append(prop_span)
            if chosen_sql_binding is None:
                chosen_sql_binding = _select_binding_for_java(
                    repo_id, comp_bindings, fallback_span=s_src.full_span
                )

            for analyzed, st_span in repo_sql_Parsed.get((repo_id, s_src.path), ()):
                if not analyzed.tables:
                    if analyzed.connected_database and analyzed.operation == "sql_ddl":
                        _add_access(
                            repo_id=repo_id,
                            binding=chosen_sql_binding,
                            access_kind="init",
                            operation="sql_ddl",
                            source_span=st_span,
                            extra_spans=seed_extra_spans,
                            file_id=s_src.file_id,
                        )
                    continue
                for tref in analyzed.tables:
                    tid, tkey = _register_table(
                        chosen_sql_binding,
                        table_name=tref.name,
                        schema_name=tref.schema_name,
                        naming_source="sql",
                        entity_name=None,
                        spans=[st_span],
                    )
                    _add_access(
                        repo_id=repo_id,
                        binding=chosen_sql_binding,
                        access_kind="init" if analyzed.access_kind != "unknown" else "unknown",
                        operation=analyzed.operation,
                        source_span=st_span,
                        extra_spans=seed_extra_spans,
                        table_id=tid,
                        table_key=tkey,
                        file_id=s_src.file_id,
                    )

        # 5D. Java persistence operations (EntityManager, JPQL, native SQL, Panache, JDBC)
        invoked_named_queries: set[str] = set()
        for op in parsed_java.operations:
            sym_obs_id = symbol_matcher.match_callable(
                op.span.repo_id,
                op.span.path,
                op.enclosing_class,
                op.enclosing_class_span,
                op.enclosing_method,
                op.enclosing_method_span,
            )
            b = _select_binding_for_java(
                repo_id,
                comp_bindings,
                pu_hint=op.persistence_unit_hint,
                entity_class=op.target_entity,
                fallback_span=op.span,
            )

            if op.kind in (
                "jpa_find",
                "jpa_refresh",
                "jpa_criteria_read",
                "panache_read",
                "jpa_persist",
                "jpa_merge",
                "jpa_remove",
                "jpa_dirty_write",
                "jpa_criteria_write",
                "panache_write",
            ):
                akind: DatabaseAccessKind = (
                    "read"
                    if op.kind in ("jpa_find", "jpa_refresh", "jpa_criteria_read", "panache_read")
                    else "write"
                )
                if op.target_entity and op.target_entity in entity_tables:
                    tid, tkey, eb, espan = entity_tables[op.target_entity]
                    eff_b = eb if op.persistence_unit_hint is None else b
                    _add_access(
                        repo_id=repo_id,
                        binding=eff_b,
                        access_kind=akind,
                        operation=op.kind,
                        source_span=op.span,
                        extra_spans=[espan],
                        table_id=tid,
                        table_key=tkey,
                        symbol_observation_id=sym_obs_id,
                        entity_name=op.target_entity,
                    )
                else:
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind="unknown",
                        operation="unresolved_entity_operation",
                        source_span=op.span,
                        symbol_observation_id=sym_obs_id,
                    )
                continue

            if op.kind == "jpa_named_query":
                qname = op.query_name or ""
                nq_def = parsed_java.named_queries.get(qname)
                if nq_def is None:
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind="unknown",
                        operation="unresolved_named_query",
                        source_span=op.span,
                        symbol_observation_id=sym_obs_id,
                        query_name=qname or None,
                    )
                    continue
                invoked_named_queries.add(qname)
                _emit_resolved_query(
                    repo_id=repo_id,
                    binding=b,
                    query_text=nq_def.query,
                    is_native=nq_def.is_native,
                    operation_label="jpa_named_native_query"
                    if nq_def.is_native
                    else "jpa_named_query",
                    call_span=op.span,
                    extra_spans=[nq_def.span],
                    sym_obs_id=sym_obs_id,
                    query_name=qname,
                    parsed_java=parsed_java,
                    entity_tables=entity_tables,
                    register_table_fn=_register_table,
                    add_access_fn=_add_access,
                )
                continue

            if op.kind == "jpa_query":
                _emit_resolved_query(
                    repo_id=repo_id,
                    binding=b,
                    query_text=op.query_text or "",
                    is_native=False,
                    operation_label="jpa_query",
                    call_span=op.span,
                    extra_spans=(),
                    sym_obs_id=sym_obs_id,
                    query_name=None,
                    parsed_java=parsed_java,
                    entity_tables=entity_tables,
                    register_table_fn=_register_table,
                    add_access_fn=_add_access,
                )
                continue

            if op.kind in ("jpa_native_query", "jdbc_query", "jdbc_update"):
                _emit_resolved_query(
                    repo_id=repo_id,
                    binding=b,
                    query_text=op.query_text or "",
                    is_native=True,
                    operation_label=op.kind,
                    call_span=op.span,
                    extra_spans=(),
                    sym_obs_id=sym_obs_id,
                    query_name=None,
                    parsed_java=parsed_java,
                    entity_tables=entity_tables,
                    register_table_fn=_register_table,
                    add_access_fn=_add_access,
                )
                continue

            # Unknown / dynamic database operation
            _add_access(
                repo_id=repo_id,
                binding=b,
                access_kind="unknown",
                operation="unresolved_operation",
                source_span=op.span,
                symbol_observation_id=sym_obs_id,
            )

        # 5E. Uninvoked @NamedQuery / @NamedNativeQuery declarations stay `mapping_only`!
        for qname, nq_def in sorted(parsed_java.named_queries.items()):
            if qname in invoked_named_queries:
                continue
            b = _select_binding_for_java(
                repo_id,
                comp_bindings,
                entity_class=nq_def.owner_class,
                fallback_span=nq_def.span,
            )
            owner_obs_id = (
                symbol_matcher.match_class(
                    nq_def.span.repo_id, nq_def.span.path, nq_def.owner_class, nq_def.span
                )
                if nq_def.owner_class
                else None
            )
            if nq_def.is_native:
                analyzed = analyze_sql_statement(nq_def.query, is_script_file=False)
                if analyzed and analyzed.tables:
                    for tref in analyzed.tables:
                        tid, tkey = _register_table(
                            b,
                            table_name=tref.name,
                            schema_name=tref.schema_name,
                            naming_source="sql",
                            entity_name=nq_def.owner_class,
                            spans=[nq_def.span],
                        )
                        _add_access(
                            repo_id=repo_id,
                            binding=b,
                            access_kind="mapping_only",
                            operation="named_query_declaration",
                            source_span=nq_def.span,
                            table_id=tid,
                            table_key=tkey,
                            symbol_observation_id=owner_obs_id,
                            query_name=qname,
                            entity_name=nq_def.owner_class,
                        )
            else:
                jpql_res = analyze_jpql_statement(nq_def.query, parsed_java.entities)
                for ename in jpql_res.entity_names:
                    if ename in entity_tables:
                        tid, tkey, _, espan = entity_tables[ename]
                        _add_access(
                            repo_id=repo_id,
                            binding=b,
                            access_kind="mapping_only",
                            operation="named_query_declaration",
                            source_span=nq_def.span,
                            extra_spans=[espan],
                            table_id=tid,
                            table_key=tkey,
                            symbol_observation_id=owner_obs_id,
                            query_name=qname,
                            entity_name=ename,
                        )

    # 6. Finalize DatastoreContext, TableContext, and deduplicated DatabaseAccessFact lists.
    datastores: list[DatastoreContext] = []
    for ds_key, acc in sorted(datastore_accum.items()):
        ev_spans, ev_ids, ev_locs = _evidence_lists(acc["spans"])
        datastores.append(
            DatastoreContext(
                datastore_id=acc["datastore_id"],
                datastore_key=ds_key,
                kind=acc["kind"],
                host=acc["host"],
                port=acc["port"],
                database_name=acc["database_name"],
                canonical_database_name=acc["canonical_database_name"],
                container_name=acc["container_name"],
                repo_id=acc["repo_id"],
                resolution_status=acc["resolution_status"],
                resolution_reason=acc["resolution_reason"],
                raw_locator=acc["raw_locator"],
                unresolved_placeholders=sorted(acc["unresolved_placeholders"]),
                evidence_spans=ev_spans,
                evidence_ids=ev_ids,
                evidence_locators=ev_locs,
            )
        )

    tables: list[TableContext] = []
    for (ds_key, canon_name), t_acc in sorted(table_accum.items()):
        ds_id = datastore_accum[ds_key]["datastore_id"]
        t_id = _sha256_json([clean_snapshot_id, "Table", ds_key, canon_name])
        ev_spans, ev_ids, ev_locs = _evidence_lists(t_acc.spans)
        tables.append(
            TableContext(
                table_id=t_id,
                table_key=f"{ds_key}:{canon_name}",
                datastore_id=ds_id,
                datastore_key=ds_key,
                name=t_acc.name,
                canonical_name=canon_name,
                schema_name=t_acc.schema_name,
                naming_source=t_acc.naming_source,
                resolution_status=t_acc.resolution_status,
                entity_names=sorted(t_acc.entity_names),
                evidence_spans=ev_spans,
                evidence_ids=ev_ids,
                evidence_locators=ev_locs,
            )
        )

    # Group raw accesses by (repo_id, access_kind, resolution_status, datastore_id, table_id,
    # symbol_observation_id, file_id, primary_span_locator) so multi-statement SQL scripts or
    # combined operations stay clean and deterministic without duplicate edges.
    grouped_accesses: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in raw_accesses:
        sp: SourceSpan = item["source_span"]
        # For SQL seed scripts with many INSERT lines into the same table (e.g. import.sql),
        # group file-level init facts per (file_id, access_kind, datastore_id, table_id)
        # while retaining every statement span in evidence_spans!
        is_file_init = item["symbol_observation_id"] is None and item["access_kind"] == "init"
        span_discriminator = (
            item["file_id"]
            if is_file_init
            else (sp.repo_id, sp.commit_sha, sp.path, sp.start_line, sp.end_line)
        )
        g_key = (
            item["repo_id"],
            item["access_kind"],
            item["resolution_status"],
            item["resolution_reason"],
            item["datastore_id"],
            item["table_id"],
            item["symbol_observation_id"],
            item["file_id"],
            span_discriminator,
        )
        existing = grouped_accesses.get(g_key)
        if existing is None:
            grouped_accesses[g_key] = {
                **item,
                "operations": {item["operation"]},
                "query_names": {item["query_name"]} if item["query_name"] else set(),
                "entity_names": {item["entity_name"]} if item["entity_name"] else set(),
                "all_spans": list(item["evidence_spans"]),
                "min_line": sp.start_line,
                "max_line": sp.end_line,
            }
        else:
            existing["operations"].add(item["operation"])
            if item["query_name"]:
                existing["query_names"].add(item["query_name"])
            if item["entity_name"]:
                existing["entity_names"].add(item["entity_name"])
            existing["all_spans"].extend(item["evidence_spans"])
            if is_file_init:
                existing["min_line"] = min(existing["min_line"], sp.start_line)
                existing["max_line"] = max(existing["max_line"], sp.end_line)

    access_facts: list[DatabaseAccessFact] = []
    for g_key in sorted(grouped_accesses, key=lambda k: tuple(str(x or "") for x in k)):
        entry = grouped_accesses[g_key]
        base_sp: SourceSpan = entry["source_span"]
        primary_span = make_span(
            base_sp.repo_id,
            base_sp.commit_sha,
            base_sp.path,
            entry["min_line"],
            entry["max_line"],
        )
        ev_spans, ev_ids, ev_locs = _evidence_lists([primary_span, *entry["all_spans"]])
        ops_sorted = sorted(entry["operations"])
        rec_id = _sha256_json(
            [
                clean_snapshot_id,
                "DatabaseAccess",
                entry["repo_id"],
                entry["access_kind"],
                entry["datastore_id"],
                entry["table_id"] or "",
                entry["symbol_observation_id"] or "",
                entry["file_id"] or "",
                evidence_locator_for_span(primary_span),
            ]
        )
        access_facts.append(
            DatabaseAccessFact(
                record_id=rec_id,
                repo_id=entry["repo_id"],
                access_kind=entry["access_kind"],
                operations=ops_sorted,
                resolution_status=entry["resolution_status"],
                resolution_reason=entry["resolution_reason"],
                datastore_id=entry["datastore_id"],
                datastore_key=entry["datastore_key"],
                table_id=entry["table_id"],
                table_key=entry["table_key"],
                symbol_observation_id=entry["symbol_observation_id"],
                file_id=entry["file_id"],
                query_names=sorted(entry["query_names"]),
                entity_names=sorted(entry["entity_names"]),
                source_span=primary_span,
                evidence_spans=ev_spans,
                evidence_ids=ev_ids,
                evidence_locators=ev_locs,
            )
        )

    binding_records.sort(key=lambda b: (b.repo_id, b.binding_name, b.datastore_key))
    access_facts.sort(key=lambda a: a.record_id)

    return DatabaseAccessGraph(
        snapshot_id=clean_snapshot_id,
        extractor=DATABASE_EXTRACTOR,
        datastores=datastores,
        bindings=binding_records,
        tables=tables,
        accesses=access_facts,
    )


def _emit_resolved_query(
    *,
    repo_id: str,
    binding: _ResolvedBinding,
    query_text: str,
    is_native: bool,
    operation_label: str,
    call_span: SourceSpan,
    extra_spans: Sequence[SourceSpan],
    sym_obs_id: str | None,
    query_name: str | None,
    parsed_java: ParsedJavaComponent,
    entity_tables: dict[str, tuple[str, str, _ResolvedBinding, SourceSpan]],
    register_table_fn: Any,
    add_access_fn: Any,
) -> None:
    if is_native:
        analyzed = analyze_sql_statement(query_text, is_script_file=False)
        if analyzed is None or not analyzed.tables or analyzed.access_kind == "unknown":
            add_access_fn(
                repo_id=repo_id,
                binding=binding,
                access_kind="unknown",
                operation=f"unresolved_{operation_label}",
                source_span=call_span,
                extra_spans=extra_spans,
                symbol_observation_id=sym_obs_id,
                query_name=query_name,
            )
            return
        for tref in analyzed.tables:
            # Match against already-mapped JPA entity tables by canonical name if present.
            matched_ent: str | None = None
            matched_spans = list(extra_spans)
            for ename, (_etid, etkey, eb, espan) in entity_tables.items():
                if (
                    eb.datastore_key == binding.datastore_key
                    and etkey.rsplit(":", 1)[-1] == tref.name.lower()
                ):
                    matched_ent = ename
                    matched_spans.append(espan)
                    break
            tid, tkey = register_table_fn(
                binding,
                table_name=tref.name,
                schema_name=tref.schema_name,
                naming_source="sql",
                entity_name=matched_ent,
                spans=[call_span, *extra_spans],
            )
            add_access_fn(
                repo_id=repo_id,
                binding=binding,
                access_kind=analyzed.access_kind,
                operation=operation_label,
                source_span=call_span,
                extra_spans=matched_spans,
                table_id=tid,
                table_key=tkey,
                symbol_observation_id=sym_obs_id,
                query_name=query_name,
                entity_name=matched_ent,
            )
        return

    jpql_res = analyze_jpql_statement(query_text, parsed_java.entities)
    if jpql_res.access_kind == "unknown" or not jpql_res.entity_names:
        add_access_fn(
            repo_id=repo_id,
            binding=binding,
            access_kind="unknown",
            operation=f"unresolved_{operation_label}",
            source_span=call_span,
            extra_spans=extra_spans,
            symbol_observation_id=sym_obs_id,
            query_name=query_name,
        )
        return

    akind: Literal["read", "write"] = "read" if jpql_res.access_kind == "read" else "write"
    for ename in jpql_res.entity_names:
        if ename not in entity_tables:
            continue
        tid, tkey, _eb, espan = entity_tables[ename]
        add_access_fn(
            repo_id=repo_id,
            binding=binding,
            access_kind=akind,
            operation=operation_label,
            source_span=call_span,
            extra_spans=[*extra_spans, espan],
            table_id=tid,
            table_key=tkey,
            symbol_observation_id=sym_obs_id,
            query_name=query_name,
            entity_name=ename,
        )
    for jt_name in jpql_res.extra_join_tables:
        tid, tkey = register_table_fn(
            binding,
            table_name=jt_name,
            schema_name=None,
            naming_source="explicit",
            entity_name=None,
            spans=[call_span, *extra_spans],
        )
        add_access_fn(
            repo_id=repo_id,
            binding=binding,
            access_kind=akind,
            operation=operation_label,
            source_span=call_span,
            extra_spans=extra_spans,
            table_id=tid,
            table_key=tkey,
            symbol_observation_id=sym_obs_id,
            query_name=query_name,
        )
