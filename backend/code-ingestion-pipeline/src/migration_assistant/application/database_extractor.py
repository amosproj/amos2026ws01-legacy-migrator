"""Framework-agnostic database access extraction orchestrator (#183).

Coordinates registered ``DatabaseBindingAdapter``, ``DatabaseAccessAdapter``, and
``ComposeDatastoreAdapter`` instances, joins extracted spans onto Graphify
``SymbolObservation`` nodes, reconciles container hosts, and builds the canonical
``DatabaseAccessGraph`` without hardcoding framework-specific syntax or config keys.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any

from app.graph_schema.models import compute_file_id, normalize_path
from migration_assistant.application.graph_context import (
    evidence_id_for_locator,
    evidence_locator_for_span,
)
from migration_assistant.application.ports.database_extraction import (
    ComposeDatastoreAdapter,
    DatabaseAccessAdapter,
    DatabaseBindingAdapter,
    KeyValueConfigParser,
)
from migration_assistant.domain.database import (
    CandidateDatastoreBinding,
    ComponentAccessInput,
    ComponentAccessOutput,
    ComponentBindingInput,
    ComposeDatastoreService,
    DatabaseRulesCatalog,
    EnvValue,
    NormalizedSourceFile,
    load_database_rules,
    make_span,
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


def _normalize_sources(
    snapshot_id: str,
    sources: Sequence[SourceFile | Mapping[str, Any]],
) -> list[NormalizedSourceFile]:
    items: list[NormalizedSourceFile] = []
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
            NormalizedSourceFile(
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


class _SymbolMatcher:
    """Joins AST class/method spans onto Graphify SymbolObservationFacts."""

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
        class_name: str | None,
        class_span: SourceSpan | None,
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
                overlapping.sort(
                    key=lambda o: (
                        abs(o.source_span.start_line - method_span.start_line),
                        o.source_span.end_line - o.source_span.start_line,
                    )
                )
                return overlapping[0].observation_id
            if len(candidates) == 1:
                return candidates[0].observation_id
        if class_name and class_span is not None:
            return self.match_class(repo_id, path, class_name, class_span)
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


class DatabaseAccessExtractor:
    """Hexagonal application orchestrator over pluggable database binding & access adapters."""

    def __init__(
        self,
        *,
        properties_parser: KeyValueConfigParser,
        env_parser: KeyValueConfigParser,
        compose_adapter: ComposeDatastoreAdapter | None = None,
        binding_adapters: Sequence[DatabaseBindingAdapter] = (),
        access_adapters: Sequence[DatabaseAccessAdapter] = (),
        rules: DatabaseRulesCatalog | None = None,
    ) -> None:
        self._rules = rules or load_database_rules()
        self._properties_parser = properties_parser
        self._env_parser = env_parser
        self._compose_adapter = compose_adapter
        self._binding_adapters: list[DatabaseBindingAdapter] = list(binding_adapters)
        self._access_adapters: list[DatabaseAccessAdapter] = list(access_adapters)

    @property
    def rules(self) -> DatabaseRulesCatalog:
        return self._rules

    @property
    def binding_adapters(self) -> tuple[DatabaseBindingAdapter, ...]:
        return tuple(self._binding_adapters)

    @property
    def access_adapters(self) -> tuple[DatabaseAccessAdapter, ...]:
        return tuple(self._access_adapters)

    def register_binding_adapter(self, adapter: DatabaseBindingAdapter) -> None:
        """Register an additional framework DatabaseBindingAdapter."""
        self._binding_adapters.append(adapter)

    def register_access_adapter(self, adapter: DatabaseAccessAdapter) -> None:
        """Register an additional framework DatabaseAccessAdapter."""
        self._access_adapters.append(adapter)

    def extract(
        self,
        *,
        snapshot_id: str,
        sources: Sequence[SourceFile | Mapping[str, Any]],
        entities: Mapping[str, EntityFact] | None = None,
        active_compose_paths: Sequence[str] | None = None,
    ) -> DatabaseAccessGraph:
        """Run all registered adapters, reconcile datastores, and build DatabaseAccessGraph."""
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

        # 1. Discover container datastores via ComposeDatastoreAdapter (if registered).
        compose_services: list[ComposeDatastoreService] = (
            self._compose_adapter.extract_compose_datastores(
                norm_sources,
                rules=self._rules,
                allowed_compose_paths=allowed_compose,
            )
            if self._compose_adapter is not None
            else []
        )
        compose_by_host: dict[str, list[ComposeDatastoreService]] = defaultdict(list)
        for svc in compose_services:
            compose_by_host[svc.container_name.lower()].append(svc)
            if svc.service_name.lower() != svc.container_name.lower():
                compose_by_host[svc.service_name.lower()].append(svc)

        # 2. Run registered DatabaseBindingAdapters and DatabaseAccessAdapters per component.
        by_repo: dict[str, list[NormalizedSourceFile]] = defaultdict(list)
        for src in norm_sources:
            by_repo[src.repo_id].append(src)

        repo_bindings: dict[str, list[CandidateDatastoreBinding]] = {}
        repo_access: dict[str, ComponentAccessOutput] = {}

        bootstrap_names = set(self._rules.liberty.bootstrap_file_names)
        for repo_id, comp_files in sorted(by_repo.items()):
            env_map: dict[str, EnvValue] = {}
            bootstrap_vars: dict[str, EnvValue] = {}
            for src in comp_files:
                if src.name.endswith(".env") or src.language == "env":
                    for entry in self._env_parser.parse(src.content):
                        env_map[entry.key] = EnvValue(
                            value=entry.value,
                            span=make_span(
                                src.repo_id,
                                src.commit_sha,
                                src.path,
                                entry.start_line,
                                entry.end_line,
                            ),
                        )
                elif src.name in bootstrap_names:
                    for entry in self._properties_parser.parse(src.content):
                        bootstrap_vars[entry.key] = EnvValue(
                            value=entry.value,
                            span=make_span(
                                src.repo_id,
                                src.commit_sha,
                                src.path,
                                entry.start_line,
                                entry.end_line,
                            ),
                        )

            shared_cache: dict[str, Any] = {}
            binding_ctx = ComponentBindingInput(
                snapshot_id=clean_snapshot_id,
                repo_id=repo_id,
                files=comp_files,
                env_map=env_map,
                bootstrap_vars=bootstrap_vars,
                rules=self._rules,
                shared_cache=shared_cache,
            )

            raw_candidates: list[CandidateDatastoreBinding] = []
            for b_adapter in self._binding_adapters:
                raw_candidates.extend(b_adapter.extract_bindings(binding_ctx))

            primary_bindings = [b for b in raw_candidates if not b.standalone_fallback]
            fallback_bindings = [b for b in raw_candidates if b.standalone_fallback]

            access_ctx = ComponentAccessInput(
                snapshot_id=clean_snapshot_id,
                repo_id=repo_id,
                files=comp_files,
                bindings=primary_bindings or fallback_bindings,
                rules=self._rules,
                shared_cache=shared_cache,
            )
            combined_access = ComponentAccessOutput()
            for a_adapter in self._access_adapters:
                part = a_adapter.extract_access(access_ctx)
                combined_access.mappings.extend(part.mappings)
                combined_access.operations.extend(part.operations)

            has_app_code_ops = bool(combined_access.mappings) or any(
                op.enclosing_class is not None for op in combined_access.operations
            )
            if primary_bindings:
                comp_bindings = primary_bindings
            elif fallback_bindings and not has_app_code_ops:
                comp_bindings = fallback_bindings
            else:
                comp_bindings = []

            has_any_access = bool(combined_access.mappings) or any(
                op.table_name is not None or op.enclosing_class is not None
                for op in combined_access.operations
            )
            if not comp_bindings and has_any_access:
                anchor_file = comp_files[0]
                comp_bindings.append(
                    CandidateDatastoreBinding(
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
                                anchor_file.repo_id,
                                anchor_file.commit_sha,
                                anchor_file.path,
                                1,
                                1,
                            )
                        ],
                    )
                )

            repo_bindings[repo_id] = comp_bindings
            repo_access[repo_id] = combined_access

        # 3. Reconcile container hostnames and hostless standalone SQL components.
        self._reconcile_compose_and_hostless_bindings(
            repo_bindings, compose_services, compose_by_host
        )

        # 4. Assemble DatastoreContext, DatastoreBindingContext, TableContext, DatabaseAccessFact.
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

        binding_records: list[DatastoreBindingContext] = []
        table_accum: dict[tuple[str, str], _TableAccumulator] = {}
        raw_accesses: list[dict[str, Any]] = []

        def _register_table(
            binding: CandidateDatastoreBinding,
            *,
            table_name: str,
            schema_name: str | None,
            naming_source: TableNamingSource,
            entity_name: str | None,
            spans: Sequence[SourceSpan],
        ) -> tuple[str, str]:
            canon = table_name.lower()
            key = (binding.datastore_key, canon)
            t_acc = table_accum.get(key)
            if t_acc is None:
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
                t_acc.update(
                    name=table_name,
                    schema_name=schema_name,
                    naming_source=naming_source,
                    entity_name=entity_name,
                    spans=spans,
                )
            t_id = _sha256_json([clean_snapshot_id, "Table", binding.datastore_key, canon])
            return t_id, f"{binding.datastore_key}:{canon}"

        def _select_binding(
            repo_id: str,
            bindings: list[CandidateDatastoreBinding],
            *,
            pu_hint: str | None = None,
            entity_class: str | None = None,
            fallback_span: SourceSpan,
        ) -> CandidateDatastoreBinding:
            if len(bindings) == 1:
                return bindings[0]
            if pu_hint:
                exact = [
                    b
                    for b in bindings
                    if b.persistence_unit == pu_hint or b.binding_name == pu_hint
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
            amb_binding = CandidateDatastoreBinding(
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
            binding: CandidateDatastoreBinding,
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
            comp_access = repo_access[repo_id]

            for b in comp_bindings:
                ds_id = datastore_accum[b.datastore_key]["datastore_id"]
                ev_spans, ev_ids, ev_locs = _evidence_lists(b.spans)
                rec_id = _sha256_json(
                    [
                        clean_snapshot_id,
                        "DatastoreBinding",
                        repo_id,
                        b.binding_name,
                        b.datastore_key,
                    ]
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

            if not comp_bindings:
                continue

            # 4A. Register entity/document -> table/collection mappings (mapping_only).
            entity_tables: dict[str, tuple[str, str, CandidateDatastoreBinding, SourceSpan]] = {}
            primary_entity_names: list[str] = []
            for mapping in comp_access.mappings:
                b = _select_binding(
                    repo_id,
                    comp_bindings,
                    pu_hint=mapping.persistence_unit_hint,
                    entity_class=mapping.entity_name,
                    fallback_span=mapping.source_span,
                )
                t_id, t_key = _register_table(
                    b,
                    table_name=mapping.table_name,
                    schema_name=mapping.schema_name,
                    naming_source=mapping.naming_source,
                    entity_name=mapping.entity_name,
                    spans=[mapping.source_span],
                )
                if mapping.is_primary_entity_table:
                    entity_tables[mapping.entity_name] = (t_id, t_key, b, mapping.source_span)
                    if mapping.entity_name not in primary_entity_names:
                        primary_entity_names.append(mapping.entity_name)
                    for alias_name in mapping.alias_entity_names:
                        entity_tables[alias_name] = (t_id, t_key, b, mapping.source_span)

                sym_obs_id = (
                    symbol_matcher.match_class(
                        mapping.enclosing_class_span.repo_id,
                        mapping.enclosing_class_span.path,
                        mapping.enclosing_class,
                        mapping.enclosing_class_span,
                    )
                    if mapping.enclosing_class and mapping.enclosing_class_span
                    else None
                )
                _add_access(
                    repo_id=repo_id,
                    binding=b,
                    access_kind="mapping_only",
                    operation=mapping.operation,
                    source_span=mapping.source_span,
                    extra_spans=mapping.extra_spans,
                    table_id=t_id,
                    table_key=t_key,
                    symbol_observation_id=sym_obs_id,
                    entity_name=mapping.entity_name,
                )

            # 4B. Schema generation initialization settings (`drop-and-create`, `ddl-generation`).
            for b in comp_bindings:
                for sg_span in b.schema_gen_spans:
                    mapped_for_binding = [
                        (tid, tkey, cname, espan)
                        for cname in sorted(primary_entity_names)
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

            # 4C. Resolve classified database operations from all registered access adapters.
            for op in comp_access.operations:
                sym_obs_id = symbol_matcher.match_callable(
                    op.source_span.repo_id,
                    op.source_span.path,
                    op.enclosing_class,
                    op.enclosing_class_span,
                    op.enclosing_method,
                    op.enclosing_method_span,
                )

                seed_extra_spans: list[SourceSpan] = []
                b: CandidateDatastoreBinding | None = None
                if op.seed_script_path:
                    s_name = PurePosixPath(op.seed_script_path).name
                    for cand_b in comp_bindings:
                        for script_ref, prop_span in cand_b.seed_script_names.items():
                            if (
                                op.seed_script_path.endswith(normalize_path(script_ref))
                                or s_name == PurePosixPath(script_ref).name
                            ):
                                b = cand_b
                                seed_extra_spans.append(prop_span)
                if b is None:
                    b = _select_binding(
                        repo_id,
                        comp_bindings,
                        pu_hint=op.persistence_unit_hint,
                        entity_class=op.target_entity,
                        fallback_span=op.source_span,
                    )

                if op.table_name is not None:
                    matched_ent = op.target_entity
                    extra_spans = [*op.extra_spans, *seed_extra_spans]
                    if matched_ent is None and op.seed_script_path is None:
                        for ename, (_etid, etkey, eb, espan) in entity_tables.items():
                            if (
                                eb.datastore_key == b.datastore_key
                                and etkey.rsplit(":", 1)[-1] == op.table_name.lower()
                            ):
                                matched_ent = ename
                                extra_spans.append(espan)
                                break
                    reg_spans = (
                        [op.source_span]
                        if op.seed_script_path is not None
                        else [op.source_span, *op.extra_spans]
                    )
                    tid, tkey = _register_table(
                        b,
                        table_name=op.table_name,
                        schema_name=op.schema_name,
                        naming_source=op.naming_source,
                        entity_name=matched_ent,
                        spans=reg_spans,
                    )
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind=op.access_kind,
                        operation=op.operation,
                        source_span=op.source_span,
                        extra_spans=extra_spans,
                        table_id=tid,
                        table_key=tkey,
                        symbol_observation_id=sym_obs_id,
                        file_id=op.file_id,
                        query_name=op.query_name,
                        entity_name=matched_ent,
                    )
                elif op.target_entity and op.target_entity in entity_tables:
                    tid, tkey, eb, espan = entity_tables[op.target_entity]
                    eff_b = eb if op.persistence_unit_hint is None else b
                    _add_access(
                        repo_id=repo_id,
                        binding=eff_b,
                        access_kind=op.access_kind,
                        operation=op.operation,
                        source_span=op.source_span,
                        extra_spans=[*op.extra_spans, espan, *seed_extra_spans],
                        table_id=tid,
                        table_key=tkey,
                        symbol_observation_id=sym_obs_id,
                        file_id=op.file_id,
                        query_name=op.query_name,
                        entity_name=op.target_entity,
                    )
                elif op.access_kind in ("init", "unknown"):
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind=op.access_kind,
                        operation=op.operation,
                        source_span=op.source_span,
                        extra_spans=[*op.extra_spans, *seed_extra_spans],
                        symbol_observation_id=sym_obs_id,
                        file_id=op.file_id,
                        query_name=op.query_name,
                    )
                else:
                    _add_access(
                        repo_id=repo_id,
                        binding=b,
                        access_kind="unknown",
                        operation=f"unresolved_{op.operation}",
                        source_span=op.source_span,
                        extra_spans=[*op.extra_spans, *seed_extra_spans],
                        symbol_observation_id=sym_obs_id,
                        file_id=op.file_id,
                        query_name=op.query_name,
                    )

        # 5. Finalize DatastoreContext, TableContext, and deduplicated DatabaseAccessFact lists.
        datastores = [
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
            for ds_key, acc in sorted(datastore_accum.items())
            for ev_spans, ev_ids, ev_locs in [_evidence_lists(acc["spans"])]
        ]

        tables = [
            TableContext(
                table_id=_sha256_json([clean_snapshot_id, "Table", ds_key, canon_name]),
                table_key=f"{ds_key}:{canon_name}",
                datastore_id=datastore_accum[ds_key]["datastore_id"],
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
            for (ds_key, canon_name), t_acc in sorted(table_accum.items())
            for ev_spans, ev_ids, ev_locs in [_evidence_lists(t_acc.spans)]
        ]

        grouped_accesses: dict[tuple[Any, ...], dict[str, Any]] = {}
        for item in raw_accesses:
            sp: SourceSpan = item["source_span"]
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

    @staticmethod
    def _reconcile_compose_and_hostless_bindings(
        repo_bindings: Mapping[str, list[CandidateDatastoreBinding]],
        compose_services: Sequence[ComposeDatastoreService],
        compose_by_host: Mapping[str, list[ComposeDatastoreService]],
    ) -> None:
        for bindings in repo_bindings.values():
            for b in bindings:
                if b.resolution_status == "resolved" and b.host:
                    matched_svcs = compose_by_host.get(b.host, [])
                    if matched_svcs:
                        distinct_containers = {
                            (
                                s.container_name.lower(),
                                s.kind,
                                (s.database_name or "").lower() or None,
                            )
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
                if (
                    b.resolution_status == "resolved"
                    and b.host is None
                    and b.canonical_database_name
                ):
                    candidates = known_host_datastores.get(
                        (b.kind, b.canonical_database_name), set()
                    )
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
