"""Publish and resolve the complete ingestion run used for a stage's evidence."""

import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from shared_contracts.records import SnapshotIdentity

from .source_fragments import SourceFragmentError
from .source_loader_adapter import LoaderFragmentFetcher

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _read_run(run_dir: Path) -> tuple[LoaderFragmentFetcher, SnapshotIdentity]:
    # Pipeline run directories are unique and never rewritten after publication.
    identity = SnapshotIdentity.model_validate_json(
        (run_dir / "snapshot-identity.json").read_text(encoding="utf-8")
    )
    return LoaderFragmentFetcher.from_export(run_dir / "sources.jsonl"), identity


def publish_source_run(root: Path, step_id: str, run_dir: Path) -> None:
    """Make a persisted, immutable run visible without replacing either of its files."""
    run_dir = run_dir.resolve()
    fetcher, identity = _read_run(run_dir)
    if fetcher.revisions_for_stage(step_id) != {
        member.repo_id: member.commit_sha for member in identity.source_members
    }:
        raise ValueError(f"The source export for {step_id} does not match the graph snapshot.")

    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="publish-", dir=root) as staging:
        pointer = Path(staging) / "run"
        pointer.write_text(os.path.relpath(run_dir, root), encoding="utf-8")
        pointer.replace(root / f"{step_id}.run")


def load_published_source_run(
    root: Path, step_id: str
) -> tuple[LoaderFragmentFetcher, SnapshotIdentity] | None:
    # FragmentPosition also accepts stages from standalone exports.
    if not re.fullmatch(r"step-[a-z0-9-]{1,45}", step_id):
        return None
    try:
        try:
            target = (root / f"{step_id}.run").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        if not target:
            raise ValueError("the published run pointer is empty")
        return _read_run((root / target).resolve())
    except (OSError, ValueError) as exc:
        logger.warning("could not load published source run for %s: %s", step_id, exc)
        raise SourceFragmentError(
            "invalid_graph_run", f"The published run for {step_id} is not readable."
        ) from exc
