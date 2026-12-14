"""Build deterministic project, stage, component, snapshot, file, and evidence context."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, cast

from app.graph_schema.models import compute_file_id, normalize_path
from migration_assistant.domain.checkout import CheckoutResult
from migration_assistant.domain.pipeline import RelationshipHandoffResult
from migration_assistant.domain.sources import LoadResult, SourceFile
from shared_contracts.records import (
    SCHEMA_VERSION,
    CodeGraphContext,
    CodeGraphFact,
    CodeGraphRecord,
    ComponentContext,
    CoverageStatus,
    EvidenceContext,
    ExternalSymbolObservationFact,
    ExtractionCoverage,
    Extractor,
    FileContext,
    GraphContext,
    ProjectContext,
    RelationshipFact,
    SnapshotIdentity,
    SourceSpan,
    StageContext,
    SymbolObservationFact,
    UnresolvedSymbolObservationFact,
)
from shared_contracts.source_file import source_lines

type EntityFact = (
    SymbolObservationFact | ExternalSymbolObservationFact | UnresolvedSymbolObservationFact
)

_GIT_SPAN_RE = re.compile(
    r"^git:(?P<repo>[^@]+)@(?P<sha>[0-9a-f]{40,64}):(?P<path>.+)#L(?P<start>\d+)-L(?P<end>\d+)$"
)
_GIT_FILE_RE = re.compile(r"^git:(?P<repo>[^@]+)@(?P<sha>[0-9a-f]{40,64}):(?P<path>.+)$")
_GIT_COMMIT_RE = re.compile(r"^git:(?P<repo>[^@]+)@(?P<sha>[0-9a-f]{40,64})$")


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def evidence_locator_for_span(span: SourceSpan) -> str:
    """Canonical Git source-span locator."""
    return f"git:{span.repo_id}@{span.commit_sha}:{span.path}#L{span.start_line}-L{span.end_line}"


def evidence_id_for_locator(locator: str) -> str:
    """Deterministic evidence ID matching the relationship handoff formula."""
    if locator.startswith("git:"):
        return "git:" + sha256(locator.encode("utf-8")).hexdigest()
    return "ref:" + sha256(locator.encode("utf-8")).hexdigest()


def parse_git_locator(locator: str) -> dict[str, Any] | None:
    """Parse canonical git locators without guessing missing fields."""
    if match := _GIT_SPAN_RE.fullmatch(locator):
        return {
            "kind": "source_span",
            "repo_id": match.group("repo"),
            "commit_sha": match.group("sha"),
            "path": normalize_path(match.group("path")),
            "start_line": int(match.group("start")),
            "end_line": int(match.group("end")),
        }
    if match := _GIT_FILE_RE.fullmatch(locator):
        return {
            "kind": "source_file",
            "repo_id": match.group("repo"),
            "commit_sha": match.group("sha"),
            "path": normalize_path(match.group("path")),
        }
    if match := _GIT_COMMIT_RE.fullmatch(locator):
        return {
            "kind": "commit",
            "repo_id": match.group("repo"),
            "commit_sha": match.group("sha"),
        }
    return None


def _normalize_source_row(row: Mapping[str, Any] | SourceFile) -> dict[str, Any]:
    if isinstance(row, SourceFile):
        return row.model_dump(by_alias=True)
    return dict(row)


def _merge_unique(existing: list[str], additions: Iterable[str]) -> list[str]:
    return sorted({*existing, *(item for item in additions if item)})


def build_graph_context(
    *,
    snapshot_id: str,
    entities: Mapping[str, EntityFact],
    relationships: Mapping[str, RelationshipFact],
    run_id: str | None = None,
    snapshot_identity: SnapshotIdentity | None = None,
    code_graphs: Sequence[CodeGraphFact | CodeGraphRecord | CodeGraphContext] = (),
    sources: Sequence[Mapping[str, Any] | SourceFile] = (),
    load_result: LoadResult | None = None,
    checkout: CheckoutResult | None = None,
    project_id: str | None = None,
    project_name: str | None = None,
    project_source: str | None = None,
    project_public_url: str | None = None,
    stage_id: str | None = None,
    ordinal: int | None = None,
    umbrella_ref: str | None = None,
    umbrella_commit_sha: str | None = None,
    failed_sources: Mapping[str, Sequence[str]] | None = None,
    relationship_issue_count: int = 0,
    handoff_issue_count: int = 0,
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
) -> GraphContext:
    """Assemble explicit project, stage, component, file, and evidence context."""
    missing_context: set[str] = set()
    clean_project_id = project_id.strip() if project_id and project_id.strip() else None
    clean_stage_id = stage_id.strip() if stage_id and stage_id.strip() else None

    project: ProjectContext | None = None
    if clean_project_id:
        project = ProjectContext(
            project_id=clean_project_id,
            name=project_name,
            source=project_source,
            public_url=project_public_url,
        )
    else:
        missing_context.add("project")

    source_rows = [_normalize_source_row(row) for row in sources]
    if not source_rows and load_result is not None:
        source_rows = [_normalize_source_row(row) for row in load_result.files]

    if not source_rows:
        missing_context.add("sources")
    if snapshot_identity is None:
        missing_context.add("snapshot_identity")
    if has_run_metadata is False or (has_run_metadata is None and run_id is None):
        missing_context.add("extraction_run_metadata")

    effective_run_id = run_id or f"snapshot-run:{snapshot_id}"

    # Determine migration stage identity strictly from explicit inputs/checkout/sources.
    source_stages = {
        str(row["stage"]).strip()
        for row in source_rows
        if isinstance(row.get("stage"), str) and row["stage"].strip()
    }
    resolved_stage_id = clean_stage_id or (checkout.stage if checkout is not None else None)
    if resolved_stage_id is None and len(source_stages) == 1:
        resolved_stage_id = next(iter(source_stages))

    stage: StageContext | None = None
    if resolved_stage_id:
        stage_key = (
            f"{project.project_id}:{resolved_stage_id}"
            if project is not None
            else f"unassigned:{resolved_stage_id}"
        )
        stage = StageContext(
            stage_key=stage_key,
            stage_id=resolved_stage_id,
            step_id=resolved_stage_id,
            project_id=project.project_id if project is not None else None,
            ordinal=ordinal,
            umbrella_ref=umbrella_ref or (checkout.umbrella_ref if checkout is not None else None),
            umbrella_commit_sha=(
                umbrella_commit_sha
                or (checkout.umbrella_commit_sha if checkout is not None else None)
            ),
        )
    else:
        missing_context.add("stage")

    # Gather component metadata from explicit sources only.
    commits_by_repo: dict[str, str] = {}
    refs_by_repo: dict[str, str] = {}
    origins_by_repo: dict[str, Literal["legacy", "target"]] = {}
    roles_by_repo: dict[str, Literal["legacy", "target", "transition", "unknown"]] = {}
    public_urls_by_repo: dict[str, str] = {}
    all_repos: set[str] = set()

    if snapshot_identity is not None:
        for member in snapshot_identity.source_members:
            all_repos.add(member.repo_id)
            commits_by_repo[member.repo_id] = member.commit_sha

    if checkout is not None:
        for member in checkout.members:
            all_repos.add(member.repo_id)
            commits_by_repo.setdefault(member.repo_id, member.commit_sha)
            refs_by_repo.setdefault(member.repo_id, member.ref)
            if member.origin in ("legacy", "target"):
                origins_by_repo.setdefault(member.repo_id, member.origin)
            if member.public_url:
                public_urls_by_repo.setdefault(member.repo_id, member.public_url.rstrip("/"))

    for row in source_rows:
        repo_id = str(row["repoId"])
        all_repos.add(repo_id)
        if commit_sha := row.get("commitSha"):
            commits_by_repo.setdefault(repo_id, str(commit_sha))
        if row.get("origin") in ("legacy", "target"):
            origins_by_repo.setdefault(repo_id, row["origin"])
        if public_url := row.get("publicUrl"):
            public_urls_by_repo.setdefault(repo_id, str(public_url).rstrip("/"))

    for cg in code_graphs:
        if isinstance(cg, CodeGraphRecord):
            cg_repo = cg.payload.repo_id
            cg_commit = cg.payload.commit_sha
        else:
            cg_repo = cg.repo_id
            cg_commit = cg.commit_sha
        all_repos.add(cg_repo)
        if cg_commit:
            commits_by_repo.setdefault(cg_repo, cg_commit)

    for fact in entities.values():
        if isinstance(fact, SymbolObservationFact):
            all_repos.add(fact.repo_id)
            all_repos.add(fact.source_span.repo_id)
            commits_by_repo.setdefault(fact.source_span.repo_id, fact.source_span.commit_sha)
        elif isinstance(fact, UnresolvedSymbolObservationFact) and fact.repo_id:
            all_repos.add(fact.repo_id)

    for repo_id, commit_sha in (commit_overrides or {}).items():
        if commit_sha:
            all_repos.add(repo_id)
            commits_by_repo.setdefault(repo_id, commit_sha)

    for repo_id, ref in (ref_overrides or {}).items():
        if ref:
            all_repos.add(repo_id)
            refs_by_repo.setdefault(repo_id, ref)

    for repo_id, public_url in (public_url_overrides or {}).items():
        if public_url:
            all_repos.add(repo_id)
            public_urls_by_repo.setdefault(repo_id, public_url.rstrip("/"))

    for repo_id, origin in (origin_fallbacks or {}).items():
        if origin in ("legacy", "target"):
            all_repos.add(repo_id)
            origins_by_repo.setdefault(repo_id, cast(Literal["legacy", "target"], origin))

    for repo_id, role in (migration_role_fallbacks or {}).items():
        if role in ("legacy", "target", "transition", "unknown"):
            all_repos.add(repo_id)
            roles_by_repo.setdefault(
                repo_id, cast(Literal["legacy", "target", "transition", "unknown"], role)
            )

    for repo_id, origin in (origin_overrides or {}).items():
        if origin in ("legacy", "target"):
            all_repos.add(repo_id)
            origins_by_repo[repo_id] = cast(Literal["legacy", "target"], origin)

    for repo_id, role in (migration_role_overrides or {}).items():
        if role in ("legacy", "target", "transition", "unknown"):
            all_repos.add(repo_id)
            roles_by_repo[repo_id] = cast(
                Literal["legacy", "target", "transition", "unknown"], role
            )

    # Index observations by repo and file path.
    obs_by_file: dict[tuple[str, str], list[EntityFact]] = defaultdict(list)
    non_file_obs_by_file: dict[tuple[str, str], list[EntityFact]] = defaultdict(list)
    members_by_repo: dict[str, list[SymbolObservationFact | UnresolvedSymbolObservationFact]] = (
        defaultdict(list)
    )
    symbol_count_by_repo: dict[str, int] = defaultdict(int)
    unresolved_count_by_repo: dict[str, int] = defaultdict(int)
    symbol_count = 0
    external_count = 0
    unresolved_count = 0

    for fact in entities.values():
        if isinstance(fact, SymbolObservationFact):
            symbol_count += 1
            members_by_repo[fact.repo_id].append(fact)
            symbol_count_by_repo[fact.repo_id] += 1
            file_key = (fact.source_span.repo_id, normalize_path(fact.source_span.path))
            obs_by_file[file_key].append(fact)
            if fact.kind != "file":
                non_file_obs_by_file[file_key].append(fact)
        elif isinstance(fact, UnresolvedSymbolObservationFact):
            unresolved_count += 1
            if fact.repo_id:
                members_by_repo[fact.repo_id].append(fact)
                unresolved_count_by_repo[fact.repo_id] += 1
                if fact.source_file:
                    file_key = (fact.repo_id, normalize_path(fact.source_file))
                    obs_by_file[file_key].append(fact)
                    if fact.kind != "file":
                        non_file_obs_by_file[file_key].append(fact)
        else:
            external_count += 1

    # Reconcile file inventory from sources + observed source spans.
    files_by_key: dict[tuple[str, str], FileContext] = {}
    selected_paths_by_repo: dict[str, set[str]] = defaultdict(set)
    covered_paths_by_repo: dict[str, set[str]] = defaultdict(set)
    uncovered_paths_by_repo: dict[str, set[str]] = defaultdict(set)

    for row in source_rows:
        repo_id = str(row["repoId"])
        path = normalize_path(str(row["path"]))
        file_key = (repo_id, path)
        selected_paths_by_repo[repo_id].add(path)
        commit_sha = str(row.get("commitSha") or commits_by_repo.get(repo_id) or "") or None
        extracted = bool(obs_by_file.get(file_key))
        if extracted:
            covered_paths_by_repo[repo_id].add(path)
            uncovered_paths_by_repo[repo_id].discard(path)
        else:
            uncovered_paths_by_repo[repo_id].add(path)
        raw_span = row.get("sourceSpan")
        if isinstance(raw_span, SourceSpan):
            span = raw_span
        elif isinstance(raw_span, Mapping):
            span = SourceSpan.model_validate(raw_span)
        else:
            content = row.get("content")
            line_count = len(source_lines(content)) if isinstance(content, str) else 0
            span = (
                SourceSpan(
                    repo_id=repo_id,
                    path=path,
                    commit_sha=commit_sha,
                    start_line=1,
                    end_line=line_count,
                )
                if commit_sha and line_count >= 1
                else None
            )
        public_url = (
            str(row["publicUrl"]).rstrip("/")
            if row.get("publicUrl")
            else public_urls_by_repo.get(repo_id)
        )
        github_url = row.get("githubUrl")
        if not github_url and public_url and commit_sha:
            github_url = f"{public_url}/blob/{commit_sha}/{path}"
        declared_ids = sorted(
            {obs.observation_id for obs in non_file_obs_by_file.get(file_key, ())}
        )
        files_by_key[file_key] = FileContext(
            file_id=compute_file_id(snapshot_id, repo_id, path),
            repo_id=repo_id,
            path=path,
            name=Path(path).name,
            commit_sha=commit_sha,
            language=str(row["language"]) if row.get("language") else None,
            size_bytes=int(row["sizeBytes"]) if row.get("sizeBytes") is not None else None,
            content_sha256=str(row["contentSha256"]) if row.get("contentSha256") else None,
            public_url=public_url,
            github_url=str(github_url) if github_url else None,
            extraction_status="extracted" if extracted else "unextracted",
            symbol_count=len(declared_ids),
            declared_observation_ids=declared_ids,
            source_span=span,
        )

    for file_key, file_obs in sorted(obs_by_file.items()):
        repo_id, path = file_key
        covered_paths_by_repo[repo_id].add(path)
        if file_key in files_by_key:
            continue
        symbol_spans = [
            obs.source_span for obs in file_obs if isinstance(obs, SymbolObservationFact)
        ]
        commit_sha = symbol_spans[0].commit_sha if symbol_spans else commits_by_repo.get(repo_id)
        max_end = max((span.end_line for span in symbol_spans), default=0)
        span = (
            SourceSpan(
                repo_id=repo_id,
                path=path,
                commit_sha=commit_sha,
                start_line=1,
                end_line=max_end,
            )
            if commit_sha and max_end >= 1
            else None
        )
        public_url = public_urls_by_repo.get(repo_id)
        declared_ids = sorted(
            {obs.observation_id for obs in non_file_obs_by_file.get(file_key, ())}
        )
        files_by_key[file_key] = FileContext(
            file_id=compute_file_id(snapshot_id, repo_id, path),
            repo_id=repo_id,
            path=path,
            name=Path(path).name,
            commit_sha=commit_sha,
            public_url=public_url,
            github_url=(
                f"{public_url}/blob/{commit_sha}/{path}" if public_url and commit_sha else None
            ),
            extraction_status="observed_only",
            symbol_count=len(declared_ids),
            declared_observation_ids=declared_ids,
            source_span=span,
        )

    # CodeGraph contexts per repository.
    cg_contexts_by_repo: dict[str, CodeGraphContext] = {}
    default_extractor = _default_extractor(snapshot_identity, entities)
    for cg in code_graphs:
        if isinstance(cg, CodeGraphRecord):
            cg_contexts_by_repo[cg.payload.repo_id] = CodeGraphContext(
                record_id=cg.record_id,
                snapshot_id=cg.snapshot_id,
                repo_id=cg.payload.repo_id,
                commit_sha=cg.payload.commit_sha,
                member_observation_ids=sorted(cg.payload.member_observation_ids),
                file_observation_ids=sorted(cg.payload.file_observation_ids),
                extractor=cg.payload.extractor,
            )
        elif isinstance(cg, CodeGraphFact):
            cg_contexts_by_repo[cg.repo_id] = CodeGraphContext(
                record_id=cg.record_id,
                snapshot_id=cg.snapshot_id,
                repo_id=cg.repo_id,
                commit_sha=cg.commit_sha,
                member_observation_ids=sorted(cg.member_observation_ids),
                file_observation_ids=sorted(cg.file_observation_ids),
                extractor=Extractor(name=cg.extractor_name, version=cg.extractor_version),
            )
        else:
            cg_contexts_by_repo[cg.repo_id] = cg

    for repo_id in sorted(all_repos):
        if repo_id in cg_contexts_by_repo:
            continue
        members = sorted(members_by_repo.get(repo_id, ()), key=lambda f: f.observation_id)
        commit_sha = commits_by_repo.get(repo_id)
        extractor = _repo_extractor(members, default_extractor)
        cg_contexts_by_repo[repo_id] = CodeGraphContext(
            record_id=_sha256_json([snapshot_id, "CodeGraph", repo_id, commit_sha or ""]),
            snapshot_id=snapshot_id,
            repo_id=repo_id,
            commit_sha=commit_sha,
            member_observation_ids=[m.observation_id for m in members],
            file_observation_ids=[m.observation_id for m in members if m.kind == "file"],
            extractor=extractor,
        )

    # Component contexts & per-component coverage / missing_context.
    normalized_failed = {
        repo_id: sorted({normalize_path(path) for path in paths})
        for repo_id, paths in (failed_sources or {}).items()
        if paths
    }
    components: list[ComponentContext] = []
    for repo_id in sorted(all_repos):
        selected = selected_paths_by_repo.get(repo_id)
        covered = covered_paths_by_repo.get(repo_id, set())
        uncovered = sorted(uncovered_paths_by_repo.get(repo_id, ()))
        comp_missing: list[str] = []
        if repo_id not in commits_by_repo:
            comp_missing.append("commit_sha")
        if repo_id not in origins_by_repo:
            comp_missing.append("origin")
        if repo_id not in roles_by_repo:
            comp_missing.append("migration_role")
        if not selected:
            comp_missing.append("sources")

        comp_unresolved = unresolved_count_by_repo.get(repo_id, 0)
        comp_failed = normalized_failed.get(repo_id, [])
        if selected is None:
            comp_coverage: CoverageStatus = "unknown"
        elif not uncovered and not comp_failed and comp_unresolved == 0:
            comp_coverage = "complete"
        else:
            comp_coverage = "partial"

        components.append(
            ComponentContext(
                repo_id=repo_id,
                commit_sha=commits_by_repo.get(repo_id),
                ref=refs_by_repo.get(repo_id),
                origin=origins_by_repo.get(repo_id),
                migration_role=roles_by_repo.get(repo_id),
                public_url=public_urls_by_repo.get(repo_id),
                selected_file_count=len(selected) if selected is not None else None,
                covered_file_count=len(covered),
                uncovered_file_count=len(uncovered) if selected is not None else None,
                symbol_count=symbol_count_by_repo.get(repo_id, 0),
                unresolved_symbol_count=comp_unresolved,
                coverage_status=comp_coverage,
                missing_context=sorted(comp_missing),
            )
        )

    # Evidence nodes from commits, files, observations, and relationships.
    evidences: dict[str, EvidenceContext] = {}

    def add_evidence(
        *,
        evidence_id: str,
        kind: Literal["source_span", "source_file", "commit", "reference"],
        locator: str,
        repo_id: str | None = None,
        commit_sha: str | None = None,
        path: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        start_column: int | None = None,
        end_column: int | None = None,
        github_url: str | None = None,
        observation_ids: Iterable[str] = (),
        file_ids: Iterable[str] = (),
        component_repo_ids: Iterable[str] = (),
        relationship_record_ids: Iterable[str] = (),
        relationship_source_observation_ids: Iterable[str] = (),
    ) -> None:
        existing = evidences.get(evidence_id)
        if existing is None:
            evidences[evidence_id] = EvidenceContext(
                evidence_id=evidence_id,
                kind=kind,
                locator=locator,
                repo_id=repo_id,
                commit_sha=commit_sha,
                path=path,
                start_line=start_line,
                end_line=end_line,
                start_column=start_column,
                end_column=end_column,
                github_url=github_url,
                observation_ids=_merge_unique([], observation_ids),
                file_ids=_merge_unique([], file_ids),
                component_repo_ids=_merge_unique([], component_repo_ids),
                relationship_record_ids=_merge_unique([], relationship_record_ids),
                relationship_source_observation_ids=_merge_unique(
                    [], relationship_source_observation_ids
                ),
            )
        else:
            evidences[evidence_id] = existing.model_copy(
                update={
                    "github_url": existing.github_url or github_url,
                    "start_column": (
                        existing.start_column if existing.start_column is not None else start_column
                    ),
                    "end_column": (
                        existing.end_column if existing.end_column is not None else end_column
                    ),
                    "observation_ids": _merge_unique(existing.observation_ids, observation_ids),
                    "file_ids": _merge_unique(existing.file_ids, file_ids),
                    "component_repo_ids": _merge_unique(
                        existing.component_repo_ids, component_repo_ids
                    ),
                    "relationship_record_ids": _merge_unique(
                        existing.relationship_record_ids, relationship_record_ids
                    ),
                    "relationship_source_observation_ids": _merge_unique(
                        existing.relationship_source_observation_ids,
                        relationship_source_observation_ids,
                    ),
                }
            )

    for comp in components:
        if comp.commit_sha:
            locator = f"git:{comp.repo_id}@{comp.commit_sha}"
            add_evidence(
                evidence_id=evidence_id_for_locator(locator),
                kind="commit",
                locator=locator,
                repo_id=comp.repo_id,
                commit_sha=comp.commit_sha,
                github_url=(
                    f"{comp.public_url}/commit/{comp.commit_sha}" if comp.public_url else None
                ),
                component_repo_ids=[comp.repo_id],
            )

    for f_ctx in files_by_key.values():
        if f_ctx.commit_sha:
            locator = f"git:{f_ctx.repo_id}@{f_ctx.commit_sha}:{f_ctx.path}"
            add_evidence(
                evidence_id=evidence_id_for_locator(locator),
                kind="source_file",
                locator=locator,
                repo_id=f_ctx.repo_id,
                commit_sha=f_ctx.commit_sha,
                path=f_ctx.path,
                github_url=f_ctx.github_url,
                file_ids=[f_ctx.file_id],
            )

    for fact in entities.values():
        if isinstance(fact, SymbolObservationFact):
            span = fact.source_span
            locator = evidence_locator_for_span(span)
            file_ctx = files_by_key.get((span.repo_id, span.path))
            pub_url = file_ctx.public_url if file_ctx else public_urls_by_repo.get(span.repo_id)
            add_evidence(
                evidence_id=evidence_id_for_locator(locator),
                kind="source_span",
                locator=locator,
                repo_id=span.repo_id,
                commit_sha=span.commit_sha,
                path=span.path,
                start_line=span.start_line,
                end_line=span.end_line,
                start_column=span.start_column,
                end_column=span.end_column,
                github_url=(
                    f"{pub_url}/blob/{span.commit_sha}/{span.path}#L{span.start_line}-L{span.end_line}"
                    if pub_url
                    else None
                ),
                observation_ids=[fact.observation_id],
                file_ids=[file_ctx.file_id] if file_ctx else (),
            )

    for rel in relationships.values():
        if rel.source_span is not None:
            span = rel.source_span
            locator = evidence_locator_for_span(span)
            file_ctx = files_by_key.get((span.repo_id, span.path))
            pub_url = file_ctx.public_url if file_ctx else public_urls_by_repo.get(span.repo_id)
            add_evidence(
                evidence_id=evidence_id_for_locator(locator),
                kind="source_span",
                locator=locator,
                repo_id=span.repo_id,
                commit_sha=span.commit_sha,
                path=span.path,
                start_line=span.start_line,
                end_line=span.end_line,
                start_column=span.start_column,
                end_column=span.end_column,
                github_url=(
                    f"{pub_url}/blob/{span.commit_sha}/{span.path}#L{span.start_line}-L{span.end_line}"
                    if pub_url
                    else None
                ),
                file_ids=[file_ctx.file_id] if file_ctx else (),
                relationship_record_ids=[rel.record_id],
                relationship_source_observation_ids=[rel.source_observation_id],
            )
    for rel in relationships.values():
        for ev_id in rel.evidence_ids:
            add_evidence(
                evidence_id=ev_id,
                kind="reference",
                locator=ev_id,
                relationship_record_ids=[rel.record_id],
                relationship_source_observation_ids=[rel.source_observation_id],
            )

    # Coverage summary
    selected_file_count = (
        sum(len(paths) for paths in selected_paths_by_repo.values())
        if selected_paths_by_repo
        else None
    )
    covered_file_count = sum(len(paths) for paths in covered_paths_by_repo.values())
    uncovered_file_count = (
        sum(len(paths) for paths in uncovered_paths_by_repo.values())
        if selected_file_count is not None
        else None
    )
    effective_skipped_count = (
        load_result.counts.skipped if load_result is not None else skipped_file_count
    )
    effective_loaded_by_language: dict[str, int] = {}
    if load_result is not None:
        effective_loaded_by_language = dict(load_result.counts.loaded_by_language)
    elif selected_paths_by_repo:
        counts_by_lang: dict[str, int] = defaultdict(int)
        for repo_id, paths in selected_paths_by_repo.items():
            for path in paths:
                lang = files_by_key[(repo_id, path)].language or "unknown"
                counts_by_lang[lang] += 1
        effective_loaded_by_language = dict(sorted(counts_by_lang.items()))
    elif loaded_by_language:
        effective_loaded_by_language = dict(sorted(loaded_by_language.items()))

    effective_skipped_by_reason = (
        dict(load_result.counts.skipped_by_reason)
        if load_result is not None
        else dict(skipped_by_reason or {})
    )

    if selected_file_count is None:
        coverage_status: CoverageStatus = "unknown"
    elif (
        bool(components)
        and all(comp.coverage_status == "complete" for comp in components)
        and uncovered_file_count == 0
        and not normalized_failed
        and unresolved_count == 0
        and relationship_issue_count == 0
        and handoff_issue_count == 0
        and (effective_skipped_count or 0) == 0
    ):
        coverage_status = "complete"
    else:
        coverage_status = "partial"

    coverage = ExtractionCoverage(
        status=coverage_status,
        selected_file_count=selected_file_count,
        covered_file_count=covered_file_count,
        uncovered_file_count=uncovered_file_count,
        skipped_file_count=effective_skipped_count,
        entity_count=len(entities),
        symbol_count=symbol_count,
        external_symbol_count=external_count,
        unresolved_symbol_count=unresolved_count,
        relationship_count=len(relationships),
        relationship_issue_count=relationship_issue_count,
        handoff_issue_count=handoff_issue_count,
        loaded_by_language=effective_loaded_by_language,
        skipped_by_reason=effective_skipped_by_reason,
        failed_sources=normalized_failed,
        uncovered_files={
            repo_id: sorted(paths)
            for repo_id, paths in sorted(uncovered_paths_by_repo.items())
            if paths
        },
    )

    return GraphContext(
        schema_version=SCHEMA_VERSION,
        snapshot_id=snapshot_id,
        analysis_id=snapshot_id,
        run_id=effective_run_id,
        project=project,
        stage=stage,
        snapshot_identity=snapshot_identity,
        components=components,
        code_graphs=sorted(cg_contexts_by_repo.values(), key=lambda cg: cg.repo_id),
        files=sorted(files_by_key.values(), key=lambda f: (f.repo_id, f.path)),
        evidences=sorted(evidences.values(), key=lambda e: e.evidence_id),
        coverage=coverage,
        missing_context=sorted(missing_context),
    )


def _default_extractor(
    snapshot_identity: SnapshotIdentity | None, entities: Mapping[str, EntityFact]
) -> Extractor:
    if snapshot_identity is not None and snapshot_identity.extractors:
        return snapshot_identity.extractors[0]
    for fact in entities.values():
        return Extractor(name=fact.extractor_name, version=fact.extractor_version)
    return Extractor(name="graphify", version="unknown")


def _repo_extractor(members: Sequence[EntityFact], fallback: Extractor) -> Extractor:
    for member in members:
        return Extractor(name=member.extractor_name, version=member.extractor_version)
    return fallback


def _read_jsonl_dicts(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _first_jsonl_snapshot_id(path: Path) -> str | None:
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            parsed = json.loads(line)
            if isinstance(parsed, Mapping) and isinstance(parsed.get("snapshotId"), str):
                return parsed["snapshotId"]
            return None
    return None


_KNOWN_HANDOFF_FILES: tuple[str, ...] = (
    "graph-context.json",
    "snapshot-identity.json",
    "sources.jsonl",
    "entities.jsonl",
    "code-graphs.jsonl",
)


@dataclass(frozen=True)
class HandoffContextInputs:
    """Validated context inputs loaded from a run/handoff directory."""

    snapshot_identity: SnapshotIdentity | None
    code_graphs: list[CodeGraphRecord | CodeGraphContext]
    sources: Sequence[Mapping[str, Any] | SourceFile]
    project_id: str | None
    project_name: str | None
    project_source: str | None
    project_public_url: str | None
    stage_id: str | None
    ordinal: int | None
    umbrella_ref: str | None
    umbrella_commit_sha: str | None
    failed_sources: dict[str, list[str]] | None
    relationship_issue_count: int | None
    handoff_issue_count: int | None
    run_id: str
    origin_overrides: Mapping[str, str]
    migration_role_overrides: Mapping[str, str]
    origin_fallbacks: Mapping[str, str]
    migration_role_fallbacks: Mapping[str, str]
    ref_overrides: dict[str, str]
    public_url_overrides: dict[str, str]
    commit_overrides: dict[str, str]
    skipped_file_count: int | None
    skipped_by_reason: dict[str, int] | None
    loaded_by_language: dict[str, int] | None
    has_run_metadata: bool | None


def load_handoff_context_inputs(
    directory: Path,
    *,
    expected_snapshot_id: str | None = None,
    project_id: str | None = None,
    project_name: str | None = None,
    project_source: str | None = None,
    project_public_url: str | None = None,
    stage_id: str | None = None,
    ordinal: int | None = None,
    snapshot_identity: SnapshotIdentity | None = None,
    sources: Sequence[Mapping[str, Any] | SourceFile] = (),
    run_id: str | None = None,
    origin_overrides: Mapping[str, str] | None = None,
    migration_role_overrides: Mapping[str, str] | None = None,
) -> HandoffContextInputs:
    """Load and validate saved run/handoff artifacts for context construction."""
    if not directory.is_dir():
        raise ValueError(f"Handoff directory does not exist: {directory}")

    graphs_dir = directory / "graphs"
    if not graphs_dir.is_dir() and not any(
        (directory / filename).is_file() for filename in _KNOWN_HANDOFF_FILES
    ):
        raise ValueError(f"Handoff directory {directory} does not contain any known handoff files")

    saved_context_path = directory / "graph-context.json"
    saved_context: GraphContext | None = None
    if saved_context_path.is_file():
        saved_context = GraphContext.model_validate_json(
            saved_context_path.read_text(encoding="utf-8")
        )

    identity_path = directory / "snapshot-identity.json"
    resolved_identity = (
        snapshot_identity
        if snapshot_identity is not None
        else (
            SnapshotIdentity.model_validate_json(identity_path.read_text(encoding="utf-8"))
            if identity_path.is_file()
            else (saved_context.snapshot_identity if saved_context else None)
        )
    )

    if expected_snapshot_id is not None:
        if resolved_identity is not None and resolved_identity.snapshot_id != expected_snapshot_id:
            raise ValueError(
                f"Handoff directory {directory} snapshot_identity {resolved_identity.snapshot_id} "
                f"does not match expected snapshot {expected_snapshot_id}"
            )
        if saved_context is not None and saved_context.snapshot_id != expected_snapshot_id:
            raise ValueError(
                f"Handoff directory {directory} graph-context snapshot {saved_context.snapshot_id} "
                f"does not match expected snapshot {expected_snapshot_id}"
            )
        if resolved_identity is None and saved_context is None:
            entities_snapshot = _first_jsonl_snapshot_id(directory / "entities.jsonl")
            if entities_snapshot is not None and entities_snapshot != expected_snapshot_id:
                raise ValueError(
                    f"Handoff directory {directory} entities snapshot {entities_snapshot} "
                    f"does not match expected snapshot {expected_snapshot_id}"
                )

    resolved_sources: Sequence[Mapping[str, Any] | SourceFile] = (
        list(sources) if sources else _read_jsonl_dicts(directory / "sources.jsonl")
    )
    code_graphs_path = directory / "code-graphs.jsonl"
    code_graphs: list[CodeGraphRecord | CodeGraphContext] = []
    if code_graphs_path.is_file():
        loaded_code_graphs = [
            CodeGraphRecord.model_validate(row) for row in _read_jsonl_dicts(code_graphs_path)
        ]
        if expected_snapshot_id is not None:
            for record in loaded_code_graphs:
                if record.snapshot_id != expected_snapshot_id:
                    raise ValueError(
                        f"Handoff directory {directory} code-graphs snapshot {record.snapshot_id} "
                        f"does not match expected snapshot {expected_snapshot_id}"
                    )
        code_graphs = list(loaded_code_graphs)
    elif saved_context is not None:
        code_graphs = list(saved_context.code_graphs)

    issues_path = directory / "relationship-issues.jsonl"
    relationship_issue_count: int | None = (
        len(_read_jsonl_dicts(issues_path))
        if issues_path.is_file()
        else (saved_context.coverage.relationship_issue_count if saved_context else None)
    )

    coverage_files = (
        sorted(graphs_dir.glob("*/extraction-coverage.json")) if graphs_dir.is_dir() else []
    )
    failed_sources: dict[str, list[str]] | None = None
    if coverage_files:
        failed_sources = {}
        for coverage_file in coverage_files:
            repo_id = coverage_file.parent.name
            data = json.loads(coverage_file.read_text(encoding="utf-8"))
            if failed := data.get("failedSources"):
                failed_sources[repo_id] = list(failed)
    elif saved_context is not None:
        failed_sources = dict(saved_context.coverage.failed_sources)

    clean_project_id = project_id.strip() if project_id and project_id.strip() else None
    saved_project = saved_context.project if saved_context else None
    resolved_project_id = clean_project_id or (saved_project.project_id if saved_project else None)
    same_project = saved_project is not None and (
        clean_project_id is None or clean_project_id == saved_project.project_id
    )
    resolved_project_name = project_name or (
        saved_project.name if same_project and saved_project else None
    )
    resolved_project_source = project_source or (
        saved_project.source if same_project and saved_project else None
    )
    resolved_project_url = project_public_url or (
        saved_project.public_url if same_project and saved_project else None
    )

    clean_stage_id = stage_id.strip() if stage_id and stage_id.strip() else None
    saved_stage = saved_context.stage if saved_context else None
    resolved_stage_id = clean_stage_id or (saved_stage.stage_id if saved_stage else None)
    same_stage = saved_stage is not None and (
        clean_stage_id is None or clean_stage_id == saved_stage.stage_id
    )
    resolved_ordinal = (
        ordinal
        if ordinal is not None
        else (saved_stage.ordinal if same_stage and saved_stage else None)
    )
    resolved_umbrella_ref = saved_stage.umbrella_ref if same_stage and saved_stage else None
    resolved_umbrella_commit_sha = (
        saved_stage.umbrella_commit_sha if same_stage and saved_stage else None
    )

    saved_origins = (
        {comp.repo_id: comp.origin for comp in saved_context.components if comp.origin}
        if saved_context is not None
        else {}
    )
    saved_roles = (
        {
            comp.repo_id: comp.migration_role
            for comp in saved_context.components
            if comp.migration_role
        }
        if saved_context is not None
        else {}
    )
    explicit_origins = dict(origin_overrides) if origin_overrides else {}
    explicit_roles = dict(migration_role_overrides) if migration_role_overrides else {}
    ref_overrides = (
        {comp.repo_id: comp.ref for comp in saved_context.components if comp.ref}
        if saved_context is not None
        else {}
    )
    public_url_overrides = (
        {comp.repo_id: comp.public_url for comp in saved_context.components if comp.public_url}
        if saved_context is not None
        else {}
    )
    commit_overrides = (
        {comp.repo_id: comp.commit_sha for comp in saved_context.components if comp.commit_sha}
        if saved_context is not None
        else {}
    )

    resolved_run_id = run_id or (saved_context.run_id if saved_context else directory.name)
    has_run_metadata: bool | None = (
        "extraction_run_metadata" not in saved_context.missing_context
        if saved_context is not None
        else None
    )
    skipped_file_count = saved_context.coverage.skipped_file_count if saved_context else None
    skipped_by_reason: dict[str, int] | None = (
        dict(saved_context.coverage.skipped_by_reason) if saved_context is not None else None
    )
    loaded_by_language: dict[str, int] | None = (
        dict(saved_context.coverage.loaded_by_language) if saved_context is not None else None
    )
    handoff_issue_count: int | None = (
        saved_context.coverage.handoff_issue_count if saved_context is not None else None
    )

    return HandoffContextInputs(
        snapshot_identity=resolved_identity,
        code_graphs=code_graphs,
        sources=resolved_sources,
        project_id=resolved_project_id,
        project_name=resolved_project_name,
        project_source=resolved_project_source,
        project_public_url=resolved_project_url,
        stage_id=resolved_stage_id,
        ordinal=resolved_ordinal,
        umbrella_ref=resolved_umbrella_ref,
        umbrella_commit_sha=resolved_umbrella_commit_sha,
        failed_sources=failed_sources,
        relationship_issue_count=relationship_issue_count,
        handoff_issue_count=handoff_issue_count,
        run_id=resolved_run_id,
        origin_overrides=explicit_origins,
        migration_role_overrides=explicit_roles,
        origin_fallbacks=saved_origins,
        migration_role_fallbacks=saved_roles,
        ref_overrides=ref_overrides,
        public_url_overrides=public_url_overrides,
        commit_overrides=commit_overrides,
        skipped_file_count=skipped_file_count,
        skipped_by_reason=skipped_by_reason,
        loaded_by_language=loaded_by_language,
        has_run_metadata=has_run_metadata,
    )


def build_context_from_handoff_dir(
    directory: Path,
    handoff: RelationshipHandoffResult,
    *,
    project_id: str | None = None,
    project_name: str | None = None,
    project_source: str | None = None,
    project_public_url: str | None = None,
    stage_id: str | None = None,
    ordinal: int | None = None,
    origin_overrides: Mapping[str, str] | None = None,
    migration_role_overrides: Mapping[str, str] | None = None,
) -> GraphContext:
    """Build ``GraphContext`` from artifacts saved in a run/handoff folder."""
    inputs = load_handoff_context_inputs(
        directory,
        expected_snapshot_id=handoff.snapshot_id,
        project_id=project_id,
        project_name=project_name,
        project_source=project_source,
        project_public_url=project_public_url,
        stage_id=stage_id,
        ordinal=ordinal,
        origin_overrides=origin_overrides,
        migration_role_overrides=migration_role_overrides,
    )
    return build_graph_context(
        snapshot_id=handoff.snapshot_id,
        entities=handoff.all_entities,
        relationships=handoff.all_relationships,
        run_id=inputs.run_id,
        snapshot_identity=inputs.snapshot_identity,
        code_graphs=inputs.code_graphs,
        sources=inputs.sources,
        project_id=inputs.project_id,
        project_name=inputs.project_name,
        project_source=inputs.project_source,
        project_public_url=inputs.project_public_url,
        stage_id=inputs.stage_id,
        ordinal=inputs.ordinal,
        umbrella_ref=inputs.umbrella_ref,
        umbrella_commit_sha=inputs.umbrella_commit_sha,
        failed_sources=inputs.failed_sources if inputs.failed_sources is not None else {},
        relationship_issue_count=(
            inputs.relationship_issue_count if inputs.relationship_issue_count is not None else 0
        ),
        handoff_issue_count=(
            len(handoff.issues)
            if handoff.issues
            else (inputs.handoff_issue_count if inputs.handoff_issue_count is not None else 0)
        ),
        origin_overrides=inputs.origin_overrides,
        migration_role_overrides=inputs.migration_role_overrides,
        origin_fallbacks=inputs.origin_fallbacks,
        migration_role_fallbacks=inputs.migration_role_fallbacks,
        ref_overrides=inputs.ref_overrides,
        public_url_overrides=inputs.public_url_overrides,
        commit_overrides=inputs.commit_overrides,
        skipped_file_count=inputs.skipped_file_count,
        skipped_by_reason=inputs.skipped_by_reason if inputs.skipped_by_reason is not None else {},
        loaded_by_language=(
            inputs.loaded_by_language if inputs.loaded_by_language is not None else {}
        ),
        has_run_metadata=(
            inputs.has_run_metadata if inputs.has_run_metadata is not None else False
        ),
    )
