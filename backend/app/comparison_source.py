"""Where ``POST /api/comparison`` gets the data for one analyzed stage (#161).

``load_stage_for`` is the only place that knows the data source. For now it
reads the newest ingestion run folder under ``$COMPARISON_RUNS_DIR/<stage>/``,
the layout of ``backend/code-ingestion-pipeline/.cache/compare``. Once #159
persists stage, component and file context in Neo4j, only this function has to
change; the comparison itself (``app.stage_compare``) stays the same.
"""

import os
from pathlib import Path

from .stage_compare import StageData, StageDataError, load_stage

COMPARISON_RUNS_DIR_ENV = "COMPARISON_RUNS_DIR"


class ComparisonSourceUnavailable(Exception):
    """The comparison data source is not configured; no stage can be loaded."""


def load_stage_for(stage: str) -> StageData:
    """Load the newest analyzed run for ``stage``.

    Raises ``ComparisonSourceUnavailable`` when the source is not configured and
    ``StageDataError`` when the stage has no usable run.
    """
    configured = os.environ.get(COMPARISON_RUNS_DIR_ENV, "").strip()
    if not configured:
        raise ComparisonSourceUnavailable(
            f"Stage comparison is not configured. Set {COMPARISON_RUNS_DIR_ENV} to a folder "
            "with one subfolder of ingestion runs per stage, for example "
            "backend/code-ingestion-pipeline/.cache/compare."
        )
    runs_root = Path(configured)
    if not runs_root.is_dir():
        raise ComparisonSourceUnavailable(
            f"{COMPARISON_RUNS_DIR_ENV} does not point to an existing folder."
        )

    stage_dir = runs_root / stage
    # Run folders are named <UTC timestamp>-<suffix> by the ingest CLI, so the
    # last name in sort order is the newest run.
    runs = sorted(path for path in stage_dir.glob("*") if path.is_dir())
    if not runs:
        raise StageDataError(stage_dir, ["no analyzed run for this stage"])
    data = load_stage(runs[-1])
    if data.stage != stage:
        raise StageDataError(runs[-1], [f"run holds stage {data.stage}, not {stage}"])
    return data
