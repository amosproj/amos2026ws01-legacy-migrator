"""Open Liberty / WebSphere Liberty and JPA persistence.xml binding adapter (#183)."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass

from migration_assistant.adapters.outbound.database.syntax_parsers import ExpatXmlConfigParser
from migration_assistant.application.ports.database_extraction import (
    DatabaseBindingAdapter,
    XmlConfigParser,
)
from migration_assistant.domain.database import (
    CandidateDatastoreBinding,
    ComponentBindingInput,
    DatabaseRulesCatalog,
    EnvValue,
    NormalizedSourceFile,
    make_span,
    parse_jdbc_url,
    resolve_placeholders,
)
from shared_contracts.records import DatastoreResolutionStatus
from shared_contracts.source_span import SourceSpan


@dataclass(frozen=True)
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


@dataclass(frozen=True)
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


def _normalize_jndi(jndi: str, prefixes: tuple[str, ...]) -> str:
    clean = jndi.strip()
    for prefix in prefixes:
        if clean.startswith(prefix):
            return clean.removeprefix(prefix)
    return clean


class LibertyJpaBindingAdapter(DatabaseBindingAdapter):
    """Extracts JPA ``persistence.xml`` and Open Liberty ``server.xml`` datastore bindings."""

    adapter_name = "liberty-jpa"

    def __init__(self, xml_parser: XmlConfigParser | None = None) -> None:
        self._xml = xml_parser or ExpatXmlConfigParser()

    def extract_bindings(self, ctx: ComponentBindingInput) -> list[CandidateDatastoreBinding]:
        rules = ctx.rules
        server_xmls = [f for f in ctx.files if f.name in rules.liberty.server_xml_names]
        persistence_xmls = [f for f in ctx.files if f.name in rules.jpa.persistence_xml_names]

        pu_decls = self._parse_persistence_units(persistence_xmls, rules)
        ctx.shared_cache["jpa_persistence_units"] = pu_decls
        ctx.shared_cache["jpa_mapping_files"] = [mf for pu in pu_decls for mf in pu.mapping_files]

        liberty_ds = self._parse_liberty_datasources(
            server_xmls, ctx.env_map, ctx.bootstrap_vars, rules
        )
        return self._resolve_bindings(ctx.repo_id, pu_decls, liberty_ds, rules)

    def _parse_liberty_datasources(
        self,
        server_xml_files: list[NormalizedSourceFile],
        env_map: dict[str, EnvValue],
        bootstrap_vars: dict[str, EnvValue],
        rules: DatabaseRulesCatalog,
    ) -> list[_LibertyDataSourceCandidate]:
        candidates: list[_LibertyDataSourceCandidate] = []
        jndi_prefixes = rules.liberty.jndi_prefixes_to_strip
        port_to_vendor = {
            v.default_port: v.kind
            for v in rules.jdbc_vendors.values()
            if v.default_port is not None
        }
        vendor_default_ports = {
            v.kind: v.default_port
            for v in rules.jdbc_vendors.values()
            if v.default_port is not None
        }
        embedded_kinds = {v.kind for v in rules.jdbc_vendors.values() if v.embedded}

        for src in server_xml_files:
            root = self._xml.parse(src.content)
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
                            src.repo_id,
                            src.commit_sha,
                            src.path,
                            var_el.start_line,
                            var_el.end_line,
                        ),
                    )

            driver_kinds: dict[str, str] = {}
            for lib_el in root.find_all("library"):
                lib_id = lib_el.attrib.get("id", "")
                blob = json.dumps([lib_el.attrib, [c.attrib for c in lib_el.children]]).lower()
                for kw, vkind in rules.liberty.vendor_keywords.items():
                    if kw.lower() in blob:
                        driver_kinds[lib_id] = vkind
                        break
            for drv_el in root.find_all("jdbcDriver"):
                drv_id = drv_el.attrib.get("id", "")
                lib_ref = drv_el.attrib.get("libraryRef", "")
                if lib_ref in driver_kinds:
                    driver_kinds[drv_id] = driver_kinds[lib_ref]

            for ds_el in root.find_all("dataSource"):
                raw_jndi = ds_el.attrib.get("jndiName", "").strip()
                ds_id = ds_el.attrib.get("id", "").strip() or None
                jndi = (
                    _normalize_jndi(raw_jndi, jndi_prefixes) if raw_jndi else (ds_id or "default")
                )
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

                drv_ref = ds_el.attrib.get("jdbcDriverRef", "")
                inferred_kind = driver_kinds.get(drv_ref, "unknown")
                if inferred_kind == "unknown":
                    for kw, vkind in rules.liberty.vendor_keywords.items():
                        if kw.lower() in prop_tag:
                            inferred_kind = vkind
                            break

                raw_url = props_attrib.get("URL") or props_attrib.get("url")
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
                    parsed_url = parse_jdbc_url(res_url.text, rules=rules)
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
                unresolved = list(
                    dict.fromkeys(
                        (
                            *res_host.unresolved_placeholders,
                            *res_port.unresolved_placeholders,
                            *res_db.unresolved_placeholders,
                        )
                    )
                )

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

                if inferred_kind == "unknown" and port_val in port_to_vendor:
                    inferred_kind = port_to_vendor[port_val]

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
                    "embedded" if inferred_kind in embedded_kinds else None
                )
                db_clean = res_db.text.strip() or None
                if port_val is None and inferred_kind in vendor_default_ports:
                    port_val = vendor_default_ports[inferred_kind]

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
        self,
        persistence_files: list[NormalizedSourceFile],
        rules: DatabaseRulesCatalog,
    ) -> list[_PersistenceUnitDecl]:
        units: list[_PersistenceUnitDecl] = []
        jndi_prefixes = rules.liberty.jndi_prefixes_to_strip
        url_props = set(rules.jpa.jdbc_url_properties)
        schema_props = set(rules.jpa.schema_generation_properties)
        inactive_schema_vals = {v.lower() for v in rules.jpa.schema_generation_inactive_values}

        for src in persistence_files:
            root = self._xml.parse(src.content)
            if root is None:
                continue
            for pu_el in root.find_all("persistence-unit"):
                u_name = pu_el.attrib.get("name", "").strip() or "default"
                jta = pu_el.child_text("jta-data-source")
                non_jta = pu_el.child_text("non-jta-data-source")
                raw_ds = jta or non_jta
                jndi = _normalize_jndi(raw_ds, jndi_prefixes) if raw_ds else None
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
                        if pname in url_props and pval:
                            jdbc_url = pval
                        if (
                            pname in schema_props
                            and pval
                            and pval.lower() not in inactive_schema_vals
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

    def _resolve_bindings(
        self,
        repo_id: str,
        pu_decls: list[_PersistenceUnitDecl],
        liberty_ds: list[_LibertyDataSourceCandidate],
        rules: DatabaseRulesCatalog,
    ) -> list[CandidateDatastoreBinding]:
        bindings: list[CandidateDatastoreBinding] = []
        by_jndi: dict[str, list[_LibertyDataSourceCandidate]] = defaultdict(list)
        for cand in liberty_ds:
            by_jndi[cand.jndi_name].append(cand)

        if pu_decls:
            for pu in pu_decls:
                if pu.jndi_name:
                    matches = by_jndi.get(pu.jndi_name, [])
                    if not matches:
                        bindings.append(
                            CandidateDatastoreBinding(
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
                            CandidateDatastoreBinding(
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
                                file_ids={pu.file_id, *(m.file_id for m in matches)},
                                spans=[pu.span, *(sp for m in matches for sp in m.spans)],
                                listed_classes=set(pu.listed_classes),
                                exclude_unlisted_classes=pu.exclude_unlisted,
                                schema_gen_spans=list(pu.schema_gen_spans),
                            )
                        )
                        continue

                    chosen = matches[0]
                    canon_db = chosen.database_name.lower() if chosen.database_name else None
                    ds_key = (
                        f"{chosen.kind}:{chosen.host}:{canon_db}"
                        if chosen.status == "resolved" and chosen.host and canon_db
                        else f"{chosen.status}:{repo_id}:{pu.jndi_name}"
                    )
                    bindings.append(
                        CandidateDatastoreBinding(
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
                    parsed_url = parse_jdbc_url(pu.jdbc_url, rules=rules)
                    if (
                        parsed_url.status == "resolved"
                        and parsed_url.host
                        and parsed_url.database_name
                    ):
                        canon_db = parsed_url.database_name.lower()
                        bindings.append(
                            CandidateDatastoreBinding(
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
                            CandidateDatastoreBinding(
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
                                resolution_reason=(
                                    parsed_url.reason or "unsupported_datasource_url"
                                ),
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
                        CandidateDatastoreBinding(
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
                    CandidateDatastoreBinding(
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
                CandidateDatastoreBinding(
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
