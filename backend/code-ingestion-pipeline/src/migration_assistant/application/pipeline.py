"""Coordinate pinned source loading and independent component graph extraction."""

import json
from collections import defaultdict
from collections.abc import Callable
from io import StringIO
from pathlib import Path

from migration_assistant.adapters.outbound.database_access import extract_database_access
from migration_assistant.application.diagnostics import capture_diagnostics
from migration_assistant.application.graph_context import build_graph_context
from migration_assistant.application.ports.git_repo import GitRepo
from migration_assistant.application.ports.pipeline import (
    GraphBuilder,
    HandoffWriter,
    PersistenceWriter,
    PipelineStorage,
    SourceLoader,
)
from migration_assistant.domain.pipeline import PipelineError, PipelineResult
from migration_assistant.domain.reference_source import ReferenceSourceConfig
from migration_assistant.domain.sources import LoadResult, SourceFile
from shared_contracts.records import CodeGraphRecord, SnapshotIdentity


class PipelineService:
    def __init__(
        self,
        *,
        git_repo: GitRepo,
        source_loader: SourceLoader,
        graph_builder: GraphBuilder,
        handoff_writer: HandoffWriter,
        storage: PipelineStorage,
        persistence_writer: PersistenceWriter,
    ) -> None:
        self.git_repo = git_repo
        self.source_loader = source_loader
        self.graph_builder = graph_builder
        self.handoff_writer = handoff_writer
        self.storage = storage
        self.persistence_writer = persistence_writer

    def run(
        self,
        config: ReferenceSourceConfig,
        output: Path,
        *,
        source_export: Path | None = None,
        on_loaded: Callable[[LoadResult], None] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> PipelineResult:
        output = output.expanduser().resolve()
        if source_export is not None:
            source_export = source_export.expanduser().resolve()
        bootstrap_log = StringIO()
        with capture_diagnostics(bootstrap_log):
            print(f"Loading stage: {config.stage}")
            checkout = self.git_repo.checkout(config)
            loaded = self.source_loader(config, checkout)
            for member in checkout.members:
                print(f"component: {member.repo_id} {member.commit_sha}")
            print(f"files loaded: {loaded.counts.loaded}")
        if not loaded.files:
            raise PipelineError(
                "No source files selected; check the stage, components and filters."
            )
        if on_loaded is not None:
            on_loaded(loaded)

        run = self.storage.create_run(output)
        (run / "bootstrap.log").write_text(bootstrap_log.getvalue(), encoding="utf-8")
        if progress is not None:
            progress(f"Run folder: {run}")
        try:
            sources_jsonl = run / "sources.jsonl"
            self.storage.write_sources(sources_jsonl, loaded.files)
            if source_export is not None:
                self.storage.write_sources(source_export, loaded.files)
            by_component: dict[str, list[SourceFile]] = defaultdict(list)
            for file in loaded.files:
                by_component[file.repo_id].append(file)
            graphs = {}
            for member in sorted(checkout.members, key=lambda member: member.repo_id):
                files = by_component.get(member.repo_id, [])
                if not files:
                    continue
                if progress is not None:
                    progress(f"Generating graph: {member.repo_id}")
                try:
                    graphs[member.repo_id] = self.graph_builder.build(
                        member, files, checkout.workspace, run / "graphs" / member.repo_id
                    )
                except (PipelineError, OSError, ValueError, RuntimeError) as error:
                    raise PipelineError(
                        f"Graph generation failed for component '{member.repo_id}': {error}"
                    ) from error
            try:
                handoff = self.handoff_writer(
                    list(graphs.values()), sources_jsonl, run, graph_mode="per-component"
                )
            except (OSError, ValueError, RuntimeError) as error:
                raise PipelineError(f"Canonical handoff failed: {error}") from error

            context = self._build_run_context(config, checkout, loaded, handoff, run)
            (run / "graph-context.json").write_text(
                context.model_dump_json(by_alias=True) + "\n", encoding="utf-8"
            )
            database_access = extract_database_access(
                snapshot_id=handoff.snapshot_id,
                sources=loaded.files,
                entities=handoff.all_entities,
            )
            (run / "database-access.json").write_text(
                database_access.model_dump_json(by_alias=True) + "\n", encoding="utf-8"
            )

            try:
                self.persistence_writer.persist_handoff(handoff, context=context)
                self.persistence_writer.persist_database_access(database_access)
            # TODO handle errors more gracefully here. This does not catch neo4j errors
            except (OSError, ValueError, RuntimeError) as error:
                raise PipelineError(f"Persistng code graph to neo4j failed: {error}") from error

        except (PipelineError, OSError, ValueError) as error:
            raise PipelineError(f"{error}; partial outputs: {run}") from error
        return PipelineResult(
            loaded,
            run,
            graphs,
            handoff.entity_count,
            handoff.relationship_count,
            handoff.snapshot_id,
        )

    @staticmethod
    def _build_run_context(config, checkout, loaded, handoff, run):
        identity_path = run / "snapshot-identity.json"
        snapshot_identity = (
            SnapshotIdentity.model_validate_json(identity_path.read_text(encoding="utf-8"))
            if identity_path.is_file()
            else None
        )
        code_graphs_path = run / "code-graphs.jsonl"
        code_graphs = (
            [
                CodeGraphRecord.model_validate_json(line)
                for line in code_graphs_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if code_graphs_path.is_file()
            else []
        )
        issues_path = run / "relationship-issues.jsonl"
        relationship_issue_count = (
            sum(1 for line in issues_path.read_text(encoding="utf-8").splitlines() if line.strip())
            if issues_path.is_file()
            else 0
        )
        failed_sources: dict[str, list[str]] = {}
        graphs_dir = run / "graphs"
        if graphs_dir.is_dir():
            for coverage_file in sorted(graphs_dir.glob("*/extraction-coverage.json")):
                data = json.loads(coverage_file.read_text(encoding="utf-8"))
                if failed := data.get("failedSources"):
                    failed_sources[coverage_file.parent.name] = list(failed)

        return build_graph_context(
            snapshot_id=handoff.snapshot_id,
            entities=handoff.all_entities,
            relationships=handoff.all_relationships,
            run_id=run.name,
            snapshot_identity=snapshot_identity,
            code_graphs=code_graphs,
            load_result=loaded,
            checkout=checkout,
            project_id=config.project_id,
            project_name=config.project_name,
            project_source=config.source,
            project_public_url=config.public_url,
            failed_sources=failed_sources,
            relationship_issue_count=relationship_issue_count,
            handoff_issue_count=len(handoff.issues),
            has_run_metadata=True,
        )
