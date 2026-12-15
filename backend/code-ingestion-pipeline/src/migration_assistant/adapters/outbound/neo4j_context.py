"""Persist, backfill, associate, and read project/stage/snapshot/file/evidence context."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, LiteralString, cast

from neo4j import ManagedTransaction

from migration_assistant.adapters.outbound.neo4j_models import (
    ALL_CORE_CONSTRAINTS,
    CODE_GRAPH,
    COMMIT,
    COMPONENT,
    COMPONENT_AT_COMMIT,
    COMPONENT_HAS_EVIDENCE,
    COMPONENT_STATE,
    DECLARES_OBSERVATION,
    EVIDENCE,
    EVIDENCES_OBSERVATION,
    EXTRACTION_RUN,
    FILE,
    FILE_AT_COMMIT,
    FILE_HAS_EVIDENCE,
    HAS_CODE_GRAPH,
    HAS_COMPONENT,
    HAS_FILE,
    HAS_MEMBER_OBSERVATION,
    HAS_SNAPSHOT,
    HAS_STAGE,
    OBSERVATION,
    OF_COMPONENT,
    PROJECT,
    RECORDED_BY,
    SCOPES_OBSERVATION,
    SELECTS_SNAPSHOT,
    SNAPSHOT,
    SNAPSHOT_HAS_EVIDENCE,
    STAGE,
)
from migration_assistant.adapters.outbound.neo4j_observations import (
    EntityFact,
    load_entities,
    load_relationships,
)
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.sources import SourceFile
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import (
    CodeGraphContext,
    CodeGraphRecord,
    GraphContext,
    RelationshipFact,
    SnapshotIdentity,
)


def persist_context(store: Neo4jGraphStore, context: GraphContext) -> None:
    """Idempotently write or associate extended context without deleting existing code facts."""
    store.ensure_constraints(ALL_CORE_CONSTRAINTS)
    context_payload = prepare_context_payload(context)
    store.execute_write(merge_context_tx, context_payload, replace_props=False)


def associate_persisted_snapshot(
    store: Neo4jGraphStore,
    snapshot_id: str,
    *,
    project_id: str | None = None,
    project_name: str | None = None,
    project_source: str | None = None,
    project_public_url: str | None = None,
    stage_id: str | None = None,
    ordinal: int | None = None,
    umbrella_ref: str | None = None,
    umbrella_commit_sha: str | None = None,
    snapshot_identity: SnapshotIdentity | None = None,
    code_graphs: Sequence[CodeGraphRecord | CodeGraphContext] = (),
    sources: Sequence[Mapping[str, Any] | SourceFile] = (),
    run_id: str | None = None,
    failed_sources: Mapping[str, Sequence[str]] | None = None,
    relationship_issue_count: int | None = None,
    handoff_issue_count: int | None = None,
    origin_overrides: Mapping[str, str] | None = None,
    migration_role_overrides: Mapping[str, str] | None = None,
    origin_fallbacks: Mapping[str, str] | None = None,
    migration_role_fallbacks: Mapping[str, str] | None = None,
    ref_overrides: Mapping[str, str] | None = None,
    public_url_overrides: Mapping[str, str] | None = None,
    commit_overrides: Mapping[str, str] | None = None,
    skipped_file_count: int | None = None,
    skipped_by_reason: Mapping[str, int] | None = None,
    loaded_by_language: Mapping[str, int] | None = None,
    has_run_metadata: bool | None = None,
    load_entities_fn: Callable[[str], Mapping[str, EntityFact]] | None = None,
    load_relationships_fn: Callable[[str], Mapping[str, RelationshipFact]] | None = None,
    load_snapshot_context_fn: Callable[[str], Mapping[str, Any]] | None = None,
    persist_context_fn: Callable[[GraphContext], None] | None = None,
) -> GraphContext:
    """Associate persisted Neo4j facts with extended project/component/snapshot context."""
    entities = (
        load_entities_fn(snapshot_id) if load_entities_fn else load_entities(store, snapshot_id)
    )
    relationships = (
        load_relationships_fn(snapshot_id)
        if load_relationships_fn
        else load_relationships(store, snapshot_id)
    )
    existing_ctx = (
        load_snapshot_context_fn(snapshot_id)
        if load_snapshot_context_fn
        else read_snapshot_context(store, snapshot_id)
    )
    existing_snap = existing_ctx.get("snapshot")
    if not entities and existing_snap is None:
        raise ValueError(f"Snapshot {snapshot_id} has no persisted observations in Neo4j")

    existing_identity: SnapshotIdentity | None = None
    if isinstance(existing_snap, Mapping) and existing_snap.get(GraphKey.SNAPSHOT_IDENTITY_JSON):
        existing_identity = SnapshotIdentity.model_validate_json(
            str(existing_snap[GraphKey.SNAPSHOT_IDENTITY_JSON])
        )

    existing_proj = existing_ctx.get("project")
    clean_project_id = project_id.strip() if project_id and project_id.strip() else None
    resolved_project_id = clean_project_id or (
        existing_proj.get(GraphKey.PROJECT_ID) if isinstance(existing_proj, Mapping) else None
    )
    same_project = isinstance(existing_proj, Mapping) and (
        clean_project_id is None or clean_project_id == existing_proj.get(GraphKey.PROJECT_ID)
    )
    resolved_project_name = project_name or (
        existing_proj.get(GraphKey.NAME) if same_project and existing_proj else None
    )
    resolved_project_source = project_source or (
        existing_proj.get(GraphKey.SOURCE) if same_project and existing_proj else None
    )
    resolved_project_url = project_public_url or (
        existing_proj.get(GraphKey.PUBLIC_URL) if same_project and existing_proj else None
    )

    existing_stages = sorted(
        (st for st in existing_ctx.get("stages", ()) if isinstance(st, Mapping)),
        key=lambda st: (
            0 if st.get(GraphKey.PROJECT_ID) else 1,
            st.get(GraphKey.ORDINAL) is None,
            st.get(GraphKey.ORDINAL) or 0,
            str(st.get(GraphKey.STAGE_KEY) or ""),
        ),
    )
    clean_stage_id = stage_id.strip() if stage_id and stage_id.strip() else None
    matched_stage = (
        next(
            (st for st in existing_stages if st.get(GraphKey.STAGE_ID) == clean_stage_id),
            None,
        )
        if clean_stage_id is not None
        else (existing_stages[0] if existing_stages else None)
    )
    resolved_stage_id = clean_stage_id or (
        matched_stage.get(GraphKey.STAGE_ID) if matched_stage else None
    )
    resolved_ordinal = (
        ordinal
        if ordinal is not None
        else (matched_stage.get(GraphKey.ORDINAL) if matched_stage else None)
    )
    resolved_umbrella_ref = umbrella_ref or (
        matched_stage.get(GraphKey.UMBRELLA_REF) if matched_stage else None
    )
    resolved_umbrella_commit_sha = umbrella_commit_sha or (
        matched_stage.get(GraphKey.UMBRELLA_COMMIT_SHA) if matched_stage else None
    )

    existing_origins: dict[str, str] = {}
    existing_roles: dict[str, str] = {}
    existing_refs: dict[str, str] = {}
    existing_public_urls: dict[str, str] = {}
    existing_commits: dict[str, str] = {}
    existing_files: list[dict[str, Any]] = []
    existing_had_sources = isinstance(existing_snap, Mapping) and (
        "sources" not in (existing_snap.get(GraphKey.MISSING_CONTEXT) or [])
    )
    for comp_entry in existing_ctx.get("components", ()):
        if not isinstance(comp_entry, Mapping):
            continue
        cs = comp_entry.get("component_state")
        comp = comp_entry.get("component")
        commit = comp_entry.get("commit")
        repo_id = (
            cs.get(GraphKey.REPO_ID)
            if isinstance(cs, Mapping)
            else (comp.get(GraphKey.REPO_ID) if isinstance(comp, Mapping) else None)
        )
        if isinstance(repo_id, str) and repo_id:
            if isinstance(cs, Mapping):
                if isinstance(cs.get(GraphKey.ORIGIN), str):
                    existing_origins[repo_id] = cs[GraphKey.ORIGIN]
                if isinstance(cs.get(GraphKey.MIGRATION_ROLE), str):
                    existing_roles[repo_id] = cs[GraphKey.MIGRATION_ROLE]
                if isinstance(cs.get(GraphKey.REF), str):
                    existing_refs[repo_id] = cs[GraphKey.REF]
                if isinstance(cs.get(GraphKey.PUBLIC_URL), str):
                    existing_public_urls[repo_id] = cs[GraphKey.PUBLIC_URL]
                if isinstance(cs.get(GraphKey.COMMIT_SHA), str):
                    existing_commits[repo_id] = cs[GraphKey.COMMIT_SHA]
            if isinstance(commit, Mapping) and isinstance(commit.get(GraphKey.REF), str):
                existing_refs.setdefault(repo_id, commit[GraphKey.REF])
            if isinstance(comp, Mapping) and isinstance(comp.get(GraphKey.PUBLIC_URL), str):
                existing_public_urls.setdefault(repo_id, comp[GraphKey.PUBLIC_URL])

        for file_props in comp_entry.get("files", ()):
            if not isinstance(file_props, Mapping):
                continue
            status = file_props.get(GraphKey.EXTRACTION_STATUS)
            if status in ("extracted", "unextracted"):
                existing_had_sources = True
                source_row: dict[str, Any] = {
                    "repoId": file_props.get(GraphKey.REPO_ID) or repo_id,
                    "path": file_props.get(GraphKey.PATH),
                    "commitSha": file_props.get(GraphKey.COMMIT_SHA),
                    "origin": existing_origins.get(str(repo_id)),
                    "language": file_props.get(GraphKey.LANGUAGE),
                    "sizeBytes": file_props.get(GraphKey.SIZE_BYTES),
                    "contentSha256": file_props.get(GraphKey.CONTENT_SHA256),
                    "publicUrl": file_props.get(GraphKey.PUBLIC_URL),
                    "githubUrl": file_props.get(GraphKey.GITHUB_URL),
                }
                span = {
                    key.removeprefix(GraphKey.SPAN_PREFIX): value
                    for key, value in file_props.items()
                    if key.startswith(GraphKey.SPAN_PREFIX)
                }
                if span:
                    source_row["sourceSpan"] = span
                existing_files.append(source_row)

    effective_sources: Sequence[Mapping[str, Any] | SourceFile] = (
        sources if sources else (existing_files if existing_had_sources else ())
    )
    merged_origin_fallbacks = {
        **existing_origins,
        **(dict(origin_fallbacks) if origin_fallbacks else {}),
    }
    merged_role_fallbacks = {
        **existing_roles,
        **(dict(migration_role_fallbacks) if migration_role_fallbacks else {}),
    }
    merged_refs = {**existing_refs, **(dict(ref_overrides) if ref_overrides else {})}
    merged_public_urls = {
        **existing_public_urls,
        **(dict(public_url_overrides) if public_url_overrides else {}),
    }
    merged_commits = {
        **existing_commits,
        **(dict(commit_overrides) if commit_overrides else {}),
    }

    existing_runs = [
        run for run in existing_ctx.get("extraction_runs", ()) if isinstance(run, Mapping)
    ]
    non_reconciled_runs = [
        run
        for run in existing_runs
        if run.get(GraphKey.STATUS) != "reconciled"
        and not str(run.get(GraphKey.RUN_ID) or "").startswith("reconciled:")
        and "extraction_run_metadata" not in (run.get(GraphKey.MISSING_CONTEXT) or [])
    ]
    latest_run = (
        sorted(non_reconciled_runs, key=lambda r: str(r.get(GraphKey.RUN_ID) or ""))[-1]
        if non_reconciled_runs
        else (
            sorted(existing_runs, key=lambda r: str(r.get(GraphKey.RUN_ID) or ""))[-1]
            if existing_runs
            else None
        )
    )

    effective_failed_sources = (
        failed_sources
        if failed_sources is not None
        else (_json_dict(latest_run.get(GraphKey.FAILED_SOURCES_JSON)) if latest_run else None)
    )
    effective_rel_issues = (
        relationship_issue_count
        if relationship_issue_count is not None
        else (int(latest_run.get(GraphKey.RELATIONSHIP_ISSUE_COUNT, 0)) if latest_run else 0)
    )
    effective_handoff_issues = (
        handoff_issue_count
        if handoff_issue_count is not None
        else (int(latest_run.get(GraphKey.HANDOFF_ISSUE_COUNT, 0)) if latest_run else 0)
    )
    effective_skipped = (
        skipped_file_count
        if skipped_file_count is not None
        else (latest_run.get(GraphKey.SKIPPED_FILE_COUNT) if latest_run else None)
    )
    effective_skipped_by_reason = (
        skipped_by_reason
        if skipped_by_reason is not None
        else (_json_dict(latest_run.get(GraphKey.SKIPPED_BY_REASON_JSON)) if latest_run else None)
    )
    effective_loaded_by_lang = (
        loaded_by_language
        if loaded_by_language is not None
        else (_json_dict(latest_run.get(GraphKey.LOADED_BY_LANGUAGE_JSON)) if latest_run else None)
    )
    effective_has_run_metadata = (
        has_run_metadata
        if has_run_metadata is not None
        else (
            isinstance(existing_snap, Mapping)
            and "extraction_run_metadata" not in (existing_snap.get(GraphKey.MISSING_CONTEXT) or [])
        )
    )

    context = build_graph_context(
        snapshot_id=snapshot_id,
        entities=entities,
        relationships=relationships,
        run_id=run_id or f"reconciled:{snapshot_id}",
        snapshot_identity=snapshot_identity or existing_identity,
        code_graphs=code_graphs,
        sources=effective_sources,
        project_id=resolved_project_id,
        project_name=resolved_project_name,
        project_source=resolved_project_source,
        project_public_url=resolved_project_url,
        stage_id=resolved_stage_id,
        ordinal=resolved_ordinal,
        umbrella_ref=resolved_umbrella_ref,
        umbrella_commit_sha=resolved_umbrella_commit_sha,
        failed_sources=effective_failed_sources,
        relationship_issue_count=effective_rel_issues,
        handoff_issue_count=effective_handoff_issues,
        origin_overrides=origin_overrides,
        migration_role_overrides=migration_role_overrides,
        origin_fallbacks=merged_origin_fallbacks,
        migration_role_fallbacks=merged_role_fallbacks,
        ref_overrides=merged_refs,
        public_url_overrides=merged_public_urls,
        commit_overrides=merged_commits,
        skipped_file_count=effective_skipped,
        skipped_by_reason=effective_skipped_by_reason,
        loaded_by_language=effective_loaded_by_lang,
        has_run_metadata=effective_has_run_metadata,
    )
    if persist_context_fn is not None:
        persist_context_fn(context)
    else:
        persist_context(store, context)
    return context


def resolve_context(
    handoff: RelationshipHandoffResult, context: GraphContext | None
) -> GraphContext:
    """Use supplied GraphContext or derive minimal context from a handoff."""
    if context is None:
        return build_graph_context(
            snapshot_id=handoff.snapshot_id,
            entities=handoff.all_entities,
            relationships=handoff.all_relationships,
            handoff_issue_count=len(handoff.issues),
            has_run_metadata=False,
        )
    if context.snapshot_id != handoff.snapshot_id:
        raise ValueError(
            f"GraphContext snapshot {context.snapshot_id} does not match "
            f"handoff snapshot {handoff.snapshot_id}"
        )
    return context


def merge_context_tx(
    tx: ManagedTransaction, payload: Mapping[str, Any], *, replace_props: bool = False
) -> None:
    """Merge snapshot, run, project, stage, component, file, and evidence context in a tx."""
    snapshot_id: str = payload[GraphKey.SNAPSHOT_ID]
    _merge_snapshot_and_run(
        tx, snapshot_id, payload[GraphKey.RUN_ID], payload, replace_props=replace_props
    )
    _merge_project_and_stage(tx, snapshot_id, payload["project"], payload["stage"])
    _merge_components(tx, snapshot_id, payload["components"], replace_props=replace_props)
    _merge_code_graphs(tx, snapshot_id, payload["code_graphs"], replace_props=replace_props)
    _merge_files(tx, snapshot_id, payload["files"], replace_props=replace_props)
    _link_snapshot_observations(tx, snapshot_id)
    _merge_evidences(tx, snapshot_id, payload["evidences"])


def delete_snapshot_context(tx: ManagedTransaction, snapshot_id: str) -> None:
    """Remove snapshot-scoped context subgraphs before atomic snapshot replacement."""
    snap_k = GraphKey.SNAPSHOT_ID
    snap_lbl = SNAPSHOT.label
    ev_lbl = EVIDENCE.label
    obs_lbl = OBSERVATION.label
    scopes = SCOPES_OBSERVATION.rel_type
    has_ev = SNAPSHOT_HAS_EVIDENCE.rel_type
    evidences = EVIDENCES_OBSERVATION.rel_type

    for model in (COMPONENT_STATE, CODE_GRAPH, FILE):
        Neo4jGraphStore.delete_nodes(tx, model, where={snap_k: snapshot_id})
    tx.run(
        cast(
            LiteralString,
            f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}})-[r:{scopes}|{has_ev}]->() DELETE r",
        ),
        snapshot_id=snapshot_id,
    ).consume()
    tx.run(
        cast(
            LiteralString,
            f"MATCH (:{ev_lbl})-[r:{evidences} {{{snap_k}: $snapshot_id}}]->"
            f"(:{obs_lbl} {{{snap_k}: $snapshot_id}}) DELETE r",
        ),
        snapshot_id=snapshot_id,
    ).consume()


def prepare_context_payload(context: GraphContext) -> dict[str, Any]:
    """Flatten GraphContext into Neo4j-primitive property maps."""
    cov = context.coverage
    snapshot_props = _compact(
        {
            GraphKey.SNAPSHOT_ID: context.snapshot_id,
            GraphKey.ANALYSIS_ID: context.analysis_id,
            GraphKey.SCHEMA_VERSION: context.schema_version,
            GraphKey.COVERAGE_STATUS: cov.status,
            GraphKey.MISSING_CONTEXT: list(context.missing_context),
            GraphKey.PROJECT_ID: context.project.project_id if context.project else None,
        }
    )
    if (ident := context.snapshot_identity) is not None:
        snapshot_props.update(
            {
                GraphKey.SOURCE_SNAPSHOT_ID: ident.source_snapshot_id,
                GraphKey.EXTRACTOR_SET_DIGEST: ident.extractor_set_digest,
                GraphKey.EXTRACTION_CONFIG_DIGEST: ident.extraction_config_digest,
                GraphKey.EXTRACTION_CONFIG_JSON: json.dumps(
                    ident.extraction_config, ensure_ascii=False
                ),
                GraphKey.EXTRACTORS_JSON: json.dumps(
                    [ext.model_dump(by_alias=True) for ext in ident.extractors],
                    ensure_ascii=False,
                ),
                GraphKey.SNAPSHOT_IDENTITY_JSON: ident.model_dump_json(by_alias=True),
            }
        )

    run_status = (
        "reconciled"
        if "extraction_run_metadata" in context.missing_context
        or context.run_id.startswith("reconciled:")
        else ("completed" if cov.status == "complete" else "partial")
    )
    run_props = _compact(
        {
            GraphKey.RUN_ID: context.run_id,
            GraphKey.SNAPSHOT_ID: context.snapshot_id,
            GraphKey.STATUS: run_status,
            GraphKey.COVERAGE_STATUS: cov.status,
            GraphKey.SELECTED_FILE_COUNT: cov.selected_file_count,
            GraphKey.COVERED_FILE_COUNT: cov.covered_file_count,
            GraphKey.UNCOVERED_FILE_COUNT: cov.uncovered_file_count,
            GraphKey.SKIPPED_FILE_COUNT: cov.skipped_file_count,
            GraphKey.ENTITY_COUNT: cov.entity_count,
            GraphKey.SYMBOL_COUNT: cov.symbol_count,
            GraphKey.EXTERNAL_SYMBOL_COUNT: cov.external_symbol_count,
            GraphKey.UNRESOLVED_SYMBOL_COUNT: cov.unresolved_symbol_count,
            GraphKey.RELATIONSHIP_COUNT: cov.relationship_count,
            GraphKey.RELATIONSHIP_ISSUE_COUNT: cov.relationship_issue_count,
            GraphKey.HANDOFF_ISSUE_COUNT: cov.handoff_issue_count,
            GraphKey.MISSING_CONTEXT: list(context.missing_context),
            GraphKey.LOADED_BY_LANGUAGE_JSON: (
                json.dumps(cov.loaded_by_language, ensure_ascii=False)
                if cov.loaded_by_language
                else None
            ),
            GraphKey.SKIPPED_BY_REASON_JSON: (
                json.dumps(cov.skipped_by_reason, ensure_ascii=False)
                if cov.skipped_by_reason
                else None
            ),
            GraphKey.FAILED_SOURCES_JSON: (
                json.dumps(cov.failed_sources, ensure_ascii=False) if cov.failed_sources else None
            ),
            GraphKey.UNCOVERED_FILES_JSON: (
                json.dumps(cov.uncovered_files, ensure_ascii=False) if cov.uncovered_files else None
            ),
        }
    )

    project_row = None
    if context.project is not None:
        project_row = {
            GraphKey.PROJECT_ID: context.project.project_id,
            "props": _compact(
                {
                    GraphKey.PROJECT_ID: context.project.project_id,
                    GraphKey.NAME: context.project.name,
                    GraphKey.SOURCE: context.project.source,
                    GraphKey.PUBLIC_URL: context.project.public_url,
                }
            ),
        }

    stage_row = None
    if (st := context.stage) is not None:
        stage_row = {
            GraphKey.STAGE_KEY: st.stage_key,
            GraphKey.STAGE_ID: st.stage_id,
            "props": _compact(
                {
                    GraphKey.STAGE_KEY: st.stage_key,
                    GraphKey.STAGE_ID: st.stage_id,
                    GraphKey.STEP_ID: st.step_id,
                    GraphKey.PROJECT_ID: st.project_id,
                    GraphKey.ORDINAL: st.ordinal,
                    GraphKey.UMBRELLA_REF: st.umbrella_ref,
                    GraphKey.UMBRELLA_COMMIT_SHA: st.umbrella_commit_sha,
                }
            ),
            "edge_props": _compact(
                {
                    GraphKey.STAGE_ID: st.stage_id,
                    GraphKey.STEP_ID: st.step_id,
                    GraphKey.ORDINAL: st.ordinal,
                    GraphKey.UMBRELLA_REF: st.umbrella_ref,
                    GraphKey.UMBRELLA_COMMIT_SHA: st.umbrella_commit_sha,
                }
            ),
        }

    components = [
        {
            GraphKey.REPO_ID: comp.repo_id,
            GraphKey.COMMIT_SHA: comp.commit_sha,
            "component_props": _compact(
                {
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.KEY: comp.repo_id,
                    GraphKey.NAME: comp.repo_id,
                    GraphKey.PUBLIC_URL: comp.public_url,
                }
            ),
            "state_props": _compact(
                {
                    GraphKey.COMPONENT_STATE_ID: f"{context.snapshot_id}:{comp.repo_id}",
                    GraphKey.SNAPSHOT_ID: context.snapshot_id,
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.COMMIT_SHA: comp.commit_sha,
                    GraphKey.REF: comp.ref,
                    GraphKey.ORIGIN: comp.origin,
                    GraphKey.MIGRATION_ROLE: comp.migration_role,
                    GraphKey.PUBLIC_URL: comp.public_url,
                    GraphKey.SELECTED_FILE_COUNT: comp.selected_file_count,
                    GraphKey.COVERED_FILE_COUNT: comp.covered_file_count,
                    GraphKey.UNCOVERED_FILE_COUNT: comp.uncovered_file_count,
                    GraphKey.SYMBOL_COUNT: comp.symbol_count,
                    GraphKey.UNRESOLVED_SYMBOL_COUNT: comp.unresolved_symbol_count,
                    GraphKey.COVERAGE_STATUS: comp.coverage_status,
                    GraphKey.MISSING_CONTEXT: list(comp.missing_context),
                }
            ),
            "commit_props": _compact(
                {
                    GraphKey.COMMIT_ID: (
                        f"{comp.repo_id}@{comp.commit_sha}" if comp.commit_sha else None
                    ),
                    GraphKey.REPO_ID: comp.repo_id,
                    GraphKey.COMMIT_SHA: comp.commit_sha,
                    GraphKey.REF: comp.ref,
                    GraphKey.PUBLIC_URL: (
                        f"{comp.public_url}/commit/{comp.commit_sha}"
                        if comp.public_url and comp.commit_sha
                        else None
                    ),
                }
            ),
        }
        for comp in context.components
    ]

    code_graphs = [
        {
            GraphKey.REPO_ID: cg.repo_id,
            "member_observation_ids": list(cg.member_observation_ids),
            "props": _compact(
                {
                    GraphKey.RECORD_ID: cg.record_id,
                    GraphKey.SNAPSHOT_ID: context.snapshot_id,
                    GraphKey.REPO_ID: cg.repo_id,
                    GraphKey.COMMIT_SHA: cg.commit_sha,
                    GraphKey.EXTRACTOR_NAME: cg.extractor.name,
                    GraphKey.EXTRACTOR_VERSION: cg.extractor.version,
                    GraphKey.MEMBER_OBSERVATION_COUNT: len(cg.member_observation_ids),
                    GraphKey.FILE_OBSERVATION_COUNT: len(cg.file_observation_ids),
                }
            ),
        }
        for cg in context.code_graphs
    ]

    files = []
    for f_ctx in context.files:
        f_props = _compact(
            {
                GraphKey.FILE_ID: f_ctx.file_id,
                GraphKey.SNAPSHOT_ID: context.snapshot_id,
                GraphKey.REPO_ID: f_ctx.repo_id,
                GraphKey.PATH: f_ctx.path,
                GraphKey.NAME: f_ctx.name,
                GraphKey.COMMIT_SHA: f_ctx.commit_sha,
                GraphKey.LANGUAGE: f_ctx.language,
                GraphKey.SIZE_BYTES: f_ctx.size_bytes,
                GraphKey.CONTENT_SHA256: f_ctx.content_sha256,
                GraphKey.PUBLIC_URL: f_ctx.public_url,
                GraphKey.GITHUB_URL: f_ctx.github_url,
                GraphKey.EXTRACTION_STATUS: f_ctx.extraction_status,
                GraphKey.SYMBOL_COUNT: f_ctx.symbol_count,
            }
        )
        if f_ctx.source_span is not None:
            f_props.update(
                {
                    f"{GraphKey.SPAN_PREFIX}{key}": value
                    for key, value in f_ctx.source_span.model_dump(exclude_none=True).items()
                }
            )
        files.append(
            {
                GraphKey.FILE_ID: f_ctx.file_id,
                GraphKey.REPO_ID: f_ctx.repo_id,
                GraphKey.COMMIT_SHA: f_ctx.commit_sha,
                "declared_observation_ids": list(f_ctx.declared_observation_ids),
                "props": f_props,
            }
        )

    evidences = [
        {
            GraphKey.EVIDENCE_ID: ev.evidence_id,
            "evidenced_observation_ids": sorted(
                {*ev.observation_ids, *ev.relationship_source_observation_ids}
            ),
            "file_ids": list(ev.file_ids),
            "component_repo_ids": list(ev.component_repo_ids),
            "props": _compact(
                {
                    GraphKey.EVIDENCE_ID: ev.evidence_id,
                    GraphKey.KIND: ev.kind,
                    GraphKey.LOCATOR: ev.locator,
                    GraphKey.REPO_ID: ev.repo_id,
                    GraphKey.COMMIT_SHA: ev.commit_sha,
                    GraphKey.PATH: ev.path,
                    GraphKey.START_LINE: ev.start_line,
                    GraphKey.END_LINE: ev.end_line,
                    GraphKey.START_COLUMN: ev.start_column,
                    GraphKey.END_COLUMN: ev.end_column,
                    GraphKey.GITHUB_URL: ev.github_url,
                }
            ),
        }
        for ev in context.evidences
    ]

    return {
        GraphKey.SNAPSHOT_ID: context.snapshot_id,
        GraphKey.RUN_ID: context.run_id,
        "snapshot_props": snapshot_props,
        "run_props": run_props,
        "project": project_row,
        "stage": stage_row,
        "components": components,
        "code_graphs": code_graphs,
        "files": files,
        "evidences": evidences,
    }


def read_snapshot_context(store: Neo4jGraphStore, snapshot_id: str) -> dict[str, Any]:
    """Read persisted project, stage, snapshot, component, file, and evidence context."""
    snap_k = GraphKey.SNAPSHOT_ID
    repo_k = GraphKey.REPO_ID
    ev_k = GraphKey.EVIDENCE_ID
    path_k = GraphKey.PATH

    snap_lbl = SNAPSHOT.label
    proj_lbl = PROJECT.label
    stage_lbl = STAGE.label
    run_lbl = EXTRACTION_RUN.label
    cs_lbl = COMPONENT_STATE.label
    comp_lbl = COMPONENT.label
    cm_lbl = COMMIT.label
    cg_lbl = CODE_GRAPH.label
    f_lbl = FILE.label
    ev_lbl = EVIDENCE.label
    obs_lbl = OBSERVATION.label

    has_snap = HAS_SNAPSHOT.rel_type
    sel_snap = SELECTS_SNAPSHOT.rel_type
    rec_by = RECORDED_BY.rel_type
    has_comp = HAS_COMPONENT.rel_type
    of_comp = OF_COMPONENT.rel_type
    at_commit = COMPONENT_AT_COMMIT.rel_type
    has_cg = HAS_CODE_GRAPH.rel_type
    has_file = HAS_FILE.rel_type
    has_ev = SNAPSHOT_HAS_EVIDENCE.rel_type
    scopes = SCOPES_OBSERVATION.rel_type
    has_member = HAS_MEMBER_OBSERVATION.rel_type
    declares = DECLARES_OBSERVATION.rel_type
    evidences = EVIDENCES_OBSERVATION.rel_type

    base = (
        store.query_one(
            cast(
                LiteralString,
                f"OPTIONAL MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
                f"OPTIONAL MATCH (p:{proj_lbl})-[:{has_snap}]->(s) "
                f"OPTIONAL MATCH (st:{stage_lbl})-[:{sel_snap}]->(s) "
                f"OPTIONAL MATCH (s)-[:{rec_by}]->(er:{run_lbl}) "
                "RETURN properties(s) AS snapshot, properties(p) AS project, "
                "collect(DISTINCT properties(st)) AS stages, "
                "collect(DISTINCT properties(er)) AS extraction_runs",
            ),
            snapshot_id=snapshot_id,
        )
        or {}
    )
    if base.get("snapshot") is None:
        return {
            "snapshot": None,
            "project": None,
            "stages": [],
            "extraction_runs": [],
            "components": [],
            "evidences": [],
            "counts": {"scoped": 0, "members": 0, "declared": 0, "evidence_links": 0},
        }

    comp_rows = store.query_all(
        cast(
            LiteralString,
            f"MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})-[:{has_comp}]->"
            f"(cs:{cs_lbl})-[:{of_comp}]->(c:{comp_lbl}) "
            f"OPTIONAL MATCH (cs)-[:{at_commit}]->(cm:{cm_lbl}) "
            f"OPTIONAL MATCH (cs)-[:{has_cg}]->(cg:{cg_lbl}) "
            f"OPTIONAL MATCH (cg)-[:{has_file}]->(f:{f_lbl}) "
            "RETURN properties(c) AS component, properties(cs) AS component_state, "
            "properties(cm) AS commit, properties(cg) AS code_graph, "
            "collect(DISTINCT properties(f)) AS files "
            f"ORDER BY component.{repo_k}",
        ),
        snapshot_id=snapshot_id,
    )
    ev_rows = store.query_all(
        cast(
            LiteralString,
            f"MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})-[:{has_ev}]->(ev:{ev_lbl}) "
            f"RETURN properties(ev) AS evidence ORDER BY ev.{ev_k}",
        ),
        snapshot_id=snapshot_id,
    )
    counts = store.query_one(
        cast(
            LiteralString,
            f"OPTIONAL MATCH (:{snap_lbl} {{{snap_k}: $snapshot_id}})"
            f"-[sc:{scopes}]->(:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            "WITH count(DISTINCT sc) AS scoped "
            f"OPTIONAL MATCH (:{cg_lbl} {{{snap_k}: $snapshot_id}})"
            f"-[hm:{has_member}]->(:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            "WITH scoped, count(DISTINCT hm) AS members "
            f"OPTIONAL MATCH (:{f_lbl} {{{snap_k}: $snapshot_id}})"
            f"-[dc:{declares}]->(:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            "WITH scoped, members, count(DISTINCT dc) AS declared "
            f"OPTIONAL MATCH (:{ev_lbl})-[evr:{evidences} {{{snap_k}: $snapshot_id}}]->"
            f"(:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            "RETURN scoped, members, declared, count(DISTINCT evr) AS evidence_links",
        ),
        snapshot_id=snapshot_id,
    )
    return {
        "snapshot": base.get("snapshot"),
        "project": base.get("project"),
        "stages": sorted(
            (item for item in base.get("stages", ()) if item),
            key=lambda st: (
                0 if st.get(GraphKey.PROJECT_ID) else 1,
                st.get(GraphKey.ORDINAL) is None,
                st.get(GraphKey.ORDINAL) or 0,
                str(st.get(GraphKey.STAGE_KEY) or ""),
            ),
        ),
        "extraction_runs": sorted(
            (item for item in base.get("extraction_runs", ()) if item),
            key=lambda run: str(run.get(GraphKey.RUN_ID) or ""),
        ),
        "components": [
            {
                "component": row["component"],
                "component_state": row["component_state"],
                "commit": row["commit"],
                "code_graph": row["code_graph"],
                "files": sorted(
                    (f for f in row["files"] if f),
                    key=lambda item: item[path_k],
                ),
            }
            for row in comp_rows
        ],
        "evidences": [row["evidence"] for row in ev_rows],
        "counts": dict(counts) if counts else {},
    }


def _merge_snapshot_and_run(
    tx: ManagedTransaction,
    snapshot_id: str,
    run_id: str,
    payload: Mapping[str, Any],
    *,
    replace_props: bool,
) -> None:
    store = Neo4jGraphStore
    store.merge_node(
        tx,
        SNAPSHOT,
        key_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        props=payload["snapshot_props"],
        replace_props=replace_props,
    )
    placeholder_run_id = f"snapshot-run:{snapshot_id}"
    if run_id != placeholder_run_id:
        _cleanup_placeholder_run(tx, snapshot_id, placeholder_run_id)
    store.merge_node(
        tx,
        EXTRACTION_RUN,
        key_values={GraphKey.RUN_ID: run_id},
        props=payload["run_props"],
        replace_props=replace_props,
    )
    store.merge_edge(
        tx,
        RECORDED_BY,
        source_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        target_values={GraphKey.RUN_ID: run_id},
        edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
        props={GraphKey.RUN_ID: run_id},
    )


def _merge_project_and_stage(
    tx: ManagedTransaction,
    snapshot_id: str,
    project: Mapping[str, Any] | None,
    stage: Mapping[str, Any] | None,
) -> None:
    store = Neo4jGraphStore
    if project is not None:
        _cleanup_other_project_links(tx, snapshot_id, project[GraphKey.PROJECT_ID])
        _cleanup_unassigned_stages(tx, snapshot_id)
        store.merge_node(
            tx,
            PROJECT,
            key_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
            props=project["props"],
            replace_props=False,
        )
        store.merge_edge(
            tx,
            HAS_SNAPSHOT,
            source_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
            target_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            props={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
        )
    if stage is not None:
        store.merge_node(
            tx,
            STAGE,
            key_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            props=stage["props"],
            replace_props=False,
        )
        store.merge_edge(
            tx,
            SELECTS_SNAPSHOT,
            source_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            target_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            edge_values={GraphKey.SNAPSHOT_ID: snapshot_id},
            props=stage["edge_props"],
        )
        if project is not None:
            store.merge_edge(
                tx,
                HAS_STAGE,
                source_values={GraphKey.PROJECT_ID: project[GraphKey.PROJECT_ID]},
                target_values={GraphKey.STAGE_KEY: stage[GraphKey.STAGE_KEY]},
            )


def _merge_components(
    tx: ManagedTransaction,
    snapshot_id: str,
    components: Sequence[Mapping[str, Any]],
    *,
    replace_props: bool,
) -> None:
    if not components:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(tx, COMPONENT, components, props_field="component_props", replace_props=False)
    store.merge_nodes(
        tx,
        COMPONENT_STATE,
        components,
        fixed_keys=snap_scope,
        props_field="state_props",
        replace_props=replace_props,
    )
    store.merge_edges(
        tx,
        HAS_COMPONENT,
        components,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    store.merge_edges(
        tx,
        OF_COMPONENT,
        components,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    commits = [row for row in components if row[GraphKey.COMMIT_SHA] is not None]
    if commits:
        store.merge_nodes(tx, COMMIT, commits, props_field="commit_props", replace_props=False)
        store.merge_edges(
            tx,
            COMPONENT_AT_COMMIT,
            commits,
            fixed_source=snap_scope,
            fixed_edge=snap_scope,
            props_from_row={
                GraphKey.REPO_ID: GraphKey.REPO_ID,
                GraphKey.COMMIT_SHA: GraphKey.COMMIT_SHA,
            },
        )


def _merge_code_graphs(
    tx: ManagedTransaction,
    snapshot_id: str,
    code_graphs: Sequence[Mapping[str, Any]],
    *,
    replace_props: bool,
) -> None:
    if not code_graphs:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(
        tx, CODE_GRAPH, code_graphs, fixed_keys=snap_scope, replace_props=replace_props
    )
    store.merge_edges(
        tx,
        HAS_CODE_GRAPH,
        code_graphs,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.REPO_ID: GraphKey.REPO_ID},
    )
    member_links = [
        {GraphKey.REPO_ID: row[GraphKey.REPO_ID], GraphKey.OBSERVATION_ID: obs_id}
        for row in code_graphs
        for obs_id in row["member_observation_ids"]
    ]
    store.merge_edges(
        tx,
        HAS_MEMBER_OBSERVATION,
        member_links,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
    )


def _merge_files(
    tx: ManagedTransaction,
    snapshot_id: str,
    files: Sequence[Mapping[str, Any]],
    *,
    replace_props: bool,
) -> None:
    if not files:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    store.merge_nodes(tx, FILE, files, fixed_keys=snap_scope, replace_props=replace_props)
    store.merge_edges(
        tx,
        HAS_FILE,
        files,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row={GraphKey.FILE_ID: GraphKey.FILE_ID},
    )
    file_commits = [
        {
            GraphKey.REPO_ID: row[GraphKey.REPO_ID],
            GraphKey.COMMIT_SHA: row[GraphKey.COMMIT_SHA],
            GraphKey.FILE_ID: row[GraphKey.FILE_ID],
            "props": {
                GraphKey.REPO_ID: row[GraphKey.REPO_ID],
                GraphKey.COMMIT_SHA: row[GraphKey.COMMIT_SHA],
            },
        }
        for row in files
        if row[GraphKey.COMMIT_SHA] is not None
    ]
    if file_commits:
        unique_commits = list(
            {
                (row[GraphKey.REPO_ID], row[GraphKey.COMMIT_SHA]): row for row in file_commits
            }.values()
        )
        store.merge_nodes(tx, COMMIT, unique_commits, replace_props=False)
        store.merge_edges(
            tx,
            FILE_AT_COMMIT,
            file_commits,
            fixed_source=snap_scope,
            fixed_edge=snap_scope,
            props_from_row={GraphKey.COMMIT_SHA: GraphKey.COMMIT_SHA},
        )
    decl_links = [
        {GraphKey.FILE_ID: row[GraphKey.FILE_ID], GraphKey.OBSERVATION_ID: obs_id}
        for row in files
        for obs_id in row["declared_observation_ids"]
    ]
    store.merge_edges(
        tx,
        DECLARES_OBSERVATION,
        decl_links,
        fixed_source=snap_scope,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
    )


def _merge_evidences(
    tx: ManagedTransaction, snapshot_id: str, evidences: Sequence[Mapping[str, Any]]
) -> None:
    if not evidences:
        return
    store = Neo4jGraphStore
    snap_scope = {GraphKey.SNAPSHOT_ID: snapshot_id}
    ev_prop = {GraphKey.EVIDENCE_ID: GraphKey.EVIDENCE_ID}
    store.merge_nodes(tx, EVIDENCE, evidences, replace_props=False)
    store.merge_edges(
        tx,
        SNAPSHOT_HAS_EVIDENCE,
        evidences,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    obs_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.OBSERVATION_ID: obs_id}
        for row in evidences
        for obs_id in row["evidenced_observation_ids"]
    ]
    store.merge_edges(
        tx,
        EVIDENCES_OBSERVATION,
        obs_links,
        fixed_target=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    file_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.FILE_ID: file_id}
        for row in evidences
        for file_id in row["file_ids"]
    ]
    store.merge_edges(
        tx,
        FILE_HAS_EVIDENCE,
        file_links,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )
    comp_links = [
        {GraphKey.EVIDENCE_ID: row[GraphKey.EVIDENCE_ID], GraphKey.REPO_ID: repo_id}
        for row in evidences
        for repo_id in row["component_repo_ids"]
    ]
    store.merge_edges(
        tx,
        COMPONENT_HAS_EVIDENCE,
        comp_links,
        fixed_source=snap_scope,
        fixed_edge=snap_scope,
        props_from_row=ev_prop,
    )


def _cleanup_placeholder_run(
    tx: ManagedTransaction, snapshot_id: str, placeholder_run_id: str
) -> None:
    snap_k = GraphKey.SNAPSHOT_ID
    run_k = GraphKey.RUN_ID
    snap_lbl = SNAPSHOT.label
    run_lbl = EXTRACTION_RUN.label
    rec_by = RECORDED_BY.rel_type
    tx.run(
        cast(
            LiteralString,
            f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}})-[r:{rec_by}]->"
            f"(placeholder:{run_lbl} {{{run_k}: $placeholder_id}}) "
            "DELETE r "
            "WITH placeholder "
            f"WHERE NOT (placeholder)<-[:{rec_by}]-() "
            "DELETE placeholder",
        ),
        snapshot_id=snapshot_id,
        placeholder_id=placeholder_run_id,
    ).consume()


def _cleanup_other_project_links(tx: ManagedTransaction, snapshot_id: str, project_id: str) -> None:
    proj_lbl = PROJECT.label
    st_lbl = STAGE.label
    snap_lbl = SNAPSHOT.label
    has_snap = HAS_SNAPSHOT.rel_type
    sel_snap = SELECTS_SNAPSHOT.rel_type
    proj_k = GraphKey.PROJECT_ID
    snap_k = GraphKey.SNAPSHOT_ID
    tx.run(
        cast(
            LiteralString,
            f"MATCH (p:{proj_lbl})-[r:{has_snap} {{{snap_k}: $snapshot_id}}]->"
            f"(:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
            f"WHERE p.{proj_k} <> $project_id "
            "DELETE r",
        ),
        snapshot_id=snapshot_id,
        project_id=project_id,
    ).consume()
    tx.run(
        cast(
            LiteralString,
            f"MATCH (st:{st_lbl})-[r:{sel_snap} {{{snap_k}: $snapshot_id}}]->"
            f"(:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
            f"WHERE st.{proj_k} IS NOT NULL AND st.{proj_k} <> $project_id "
            "DELETE r",
        ),
        snapshot_id=snapshot_id,
        project_id=project_id,
    ).consume()


def _cleanup_unassigned_stages(tx: ManagedTransaction, snapshot_id: str) -> None:
    st_lbl = STAGE.label
    snap_lbl = SNAPSHOT.label
    sel_snap = SELECTS_SNAPSHOT.rel_type
    has_stage = HAS_STAGE.rel_type
    st_key = GraphKey.STAGE_KEY
    snap_k = GraphKey.SNAPSHOT_ID
    tx.run(
        cast(
            LiteralString,
            f"MATCH (st:{st_lbl})-[r:{sel_snap} {{{snap_k}: $snapshot_id}}]->"
            f"(:{snap_lbl} {{{snap_k}: $snapshot_id}}) "
            f"WHERE st.{st_key} STARTS WITH $unassigned_prefix "
            "DELETE r "
            "WITH st "
            f"WHERE NOT (st)-[:{sel_snap}]->() AND NOT ()-[:{has_stage}]->(st) "
            "DELETE st",
        ),
        snapshot_id=snapshot_id,
        unassigned_prefix="unassigned:",
    ).consume()


def _link_snapshot_observations(tx: ManagedTransaction, snapshot_id: str) -> None:
    snap_k = GraphKey.SNAPSHOT_ID
    snap_lbl = SNAPSHOT.label
    obs_lbl = OBSERVATION.label
    scopes = SCOPES_OBSERVATION.rel_type
    tx.run(
        cast(
            LiteralString,
            f"MATCH (s:{snap_lbl} {{{snap_k}: $snapshot_id}}), "
            f"(o:{obs_lbl} {{{snap_k}: $snapshot_id}}) "
            f"MERGE (s)-[:{scopes} {{{snap_k}: $snapshot_id}}]->(o)",
        ),
        snapshot_id=snapshot_id,
    ).consume()


def _compact(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in mapping.items() if value is not None}


def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        loaded = json.loads(raw)
        if isinstance(loaded, Mapping):
            return dict(loaded)
    return {}
