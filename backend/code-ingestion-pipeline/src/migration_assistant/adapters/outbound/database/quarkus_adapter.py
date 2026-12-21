"""Quarkus / MicroProfile datasource binding and Hibernate ORM Panache access adapters (#183)."""

from __future__ import annotations

from migration_assistant.adapters.outbound.database.java_ast import get_or_parse_component_java
from migration_assistant.adapters.outbound.database.syntax_parsers import (
    ExpatXmlConfigParser,
    JavaPropertiesConfigParser,
)
from migration_assistant.application.ports.database_extraction import (
    DatabaseAccessAdapter,
    DatabaseBindingAdapter,
    KeyValueConfigParser,
    XmlConfigParser,
)
from migration_assistant.domain.database import (
    CandidateDatastoreBinding,
    ComponentAccessInput,
    ComponentAccessOutput,
    ComponentBindingInput,
    EnvValue,
    ExtractedAccessOperation,
    KeyValueEntry,
    active_properties_map,
    make_span,
    parse_jdbc_url,
    resolve_placeholders,
)
from shared_contracts.source_span import SourceSpan


class QuarkusDatasourceBindingAdapter(DatabaseBindingAdapter):
    """Extracts Quarkus / MicroProfile ``quarkus.datasource.*`` bindings from ``.properties``."""

    adapter_name = "quarkus-datasource"

    def __init__(self, properties_parser: KeyValueConfigParser | None = None) -> None:
        self._properties = properties_parser or JavaPropertiesConfigParser()

    def extract_bindings(self, ctx: ComponentBindingInput) -> list[CandidateDatastoreBinding]:
        q_rules = ctx.rules.quarkus
        prefix = q_rules.datasource_prefix
        url_suffixes = set(q_rules.url_suffixes)
        kind_suffixes = set(q_rules.kind_suffixes)
        inactive_schema = {v.lower() for v in q_rules.schema_generation_inactive_values}
        disabled_scripts = {v.lower() for v in q_rules.disabled_sql_load_script_values}

        bindings: list[CandidateDatastoreBinding] = []
        for src in ctx.files:
            if src.name not in q_rules.config_file_names:
                continue
            entries = self._properties.parse(src.content)
            active = active_properties_map(
                entries,
                override_profile=q_rules.active_override_profile,
                ignored_profiles=q_rules.ignored_profiles,
            )
            var_map: dict[str, EnvValue] = {
                k: EnvValue(
                    value=e.value,
                    span=make_span(src.repo_id, src.commit_sha, src.path, e.start_line, e.end_line),
                )
                for k, e in active.items()
            }

            ds_urls: dict[str, KeyValueEntry] = {}
            ds_meta_entries: dict[str, list[KeyValueEntry]] = {}
            for key, entry in active.items():
                if not key.startswith(prefix):
                    continue
                rem = key.removeprefix(prefix)
                if rem in url_suffixes:
                    ds_urls["default"] = entry
                elif rem in kind_suffixes:
                    ds_meta_entries.setdefault("default", []).append(entry)
                elif "." in rem:
                    ds_name, ds_subkey = rem.split(".", 1)
                    clean_ds = ds_name.strip('"')
                    if clean_ds == "jdbc":
                        continue
                    if ds_subkey in url_suffixes:
                        ds_urls[clean_ds] = entry
                    elif ds_subkey in kind_suffixes:
                        ds_meta_entries.setdefault(clean_ds, []).append(entry)

            if not ds_urls:
                continue

            schema_gen_spans: list[SourceSpan] = []
            for sg_key in q_rules.schema_generation_keys:
                gen_entry = active.get(sg_key)
                if gen_entry is not None:
                    gen_res = resolve_placeholders(
                        gen_entry.value, env_map=ctx.env_map, var_map=var_map
                    )
                    if gen_res.text.strip().lower() not in inactive_schema:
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
            load_entry = active.get(q_rules.sql_load_script_key)
            if load_entry is not None:
                load_res = resolve_placeholders(
                    load_entry.value, env_map=ctx.env_map, var_map=var_map
                )
                raw_scripts = load_res.text.strip()
                if raw_scripts.lower() not in disabled_scripts:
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
            elif schema_gen_spans and q_rules.default_sql_load_script:
                seed_scripts[q_rules.default_sql_load_script] = schema_gen_spans[0]

            for ds_name, url_entry in sorted(ds_urls.items()):
                spans = [
                    make_span(
                        src.repo_id,
                        src.commit_sha,
                        src.path,
                        url_entry.start_line,
                        url_entry.end_line,
                    )
                ]
                for meta_entry in ds_meta_entries.get(ds_name, ()):
                    spans.append(
                        make_span(
                            src.repo_id,
                            src.commit_sha,
                            src.path,
                            meta_entry.start_line,
                            meta_entry.end_line,
                        )
                    )

                res_url = resolve_placeholders(
                    url_entry.value, env_map=ctx.env_map, var_map=var_map
                )
                spans.extend(res_url.used_spans)
                if res_url.unresolved_placeholders:
                    bindings.append(
                        CandidateDatastoreBinding(
                            repo_id=ctx.repo_id,
                            binding_name=ds_name,
                            datastore_key=f"unresolved:{ctx.repo_id}:{ds_name}",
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

                parsed_url = parse_jdbc_url(res_url.text, rules=ctx.rules)
                if (
                    parsed_url.status != "resolved"
                    or not parsed_url.host
                    or not parsed_url.database_name
                ):
                    bindings.append(
                        CandidateDatastoreBinding(
                            repo_id=ctx.repo_id,
                            binding_name=ds_name,
                            datastore_key=f"unsupported:{ctx.repo_id}:{ds_name}",
                            kind=parsed_url.kind,
                            host=parsed_url.host,
                            port=parsed_url.port,
                            database_name=parsed_url.database_name,
                            canonical_database_name=(
                                parsed_url.database_name.lower()
                                if parsed_url.database_name
                                else None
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
                bindings.append(
                    CandidateDatastoreBinding(
                        repo_id=ctx.repo_id,
                        binding_name=ds_name,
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


class QuarkusPanacheAccessAdapter(DatabaseAccessAdapter):
    """Extracts Quarkus Hibernate ORM Panache entity and repository read/write operations."""

    adapter_name = "quarkus-panache"

    def __init__(self, xml_parser: XmlConfigParser | None = None) -> None:
        self._xml_parser = xml_parser or ExpatXmlConfigParser()

    def extract_access(self, ctx: ComponentAccessInput) -> ComponentAccessOutput:
        parsed_java = get_or_parse_component_java(
            ctx.files,
            ctx.shared_cache,
            rules=ctx.rules,
            xml_parser=self._xml_parser,
        )
        output = ComponentAccessOutput()
        for op in parsed_java.operations:
            if op.kind not in ("panache_read", "panache_write"):
                continue
            akind = "read" if op.kind == "panache_read" else "write"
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
        return output
