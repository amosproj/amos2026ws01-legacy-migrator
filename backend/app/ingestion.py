"""On-demand ingestion of a reference stage inside the application container.

The tester launcher preloads one stage at startup. This module makes the same
pipeline available at runtime: a single background job runs
``migration_assistant.api.ingest_step`` for a requested stage, publishes the
resulting source export and reports status for the UI to poll.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from migration_assistant.api import ingest_step
from migration_assistant.domain.reference_source import (
    ConfigError,
    ReferenceSourceConfig,
    load_config,
)

logger = logging.getLogger(__name__)

STAGE_TAG_PREFIX = "step-"
BACKEND_DIR = Path(__file__).resolve().parents[1]
PIPELINE_CONFIG_DIR = BACKEND_DIR / "code-ingestion-pipeline" / "config"
DEFAULT_OUTPUT_DIR = BACKEND_DIR / ".cache" / "ingestion"


class IngestionStatus(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class IngestionJob(BaseModel):
    """Snapshot of the single ingestion job, replaced atomically on change."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    status: IngestionStatus = IngestionStatus.IDLE
    step_id: str | None = None
    snapshot_id: str | None = None
    entity_count: int | None = None
    relationship_count: int | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True)
class IngestionOutcome:
    """The persisted result of one completed ingestion run."""

    step_id: str
    snapshot_id: str
    entity_count: int
    relationship_count: int


class IngestionError(Exception):
    """An ingestion run could not be started or completed."""


class IngestionAlreadyRunning(IngestionError):
    """A second run was requested while one is still active."""

    def __init__(self, step_id: str) -> None:
        super().__init__(f"Ingestion for {step_id} is already running.")
        self.step_id = step_id


class UnknownStageError(IngestionError):
    """The requested stage is not a tag of the configured reference source."""


class StageListUnavailable(IngestionError):
    """The reference source tags could not be read."""


type IngestionRunner = Callable[[str, Callable[[str], None]], IngestionOutcome]
type StageLister = Callable[[], list[str]]
type SuccessCallback = Callable[[IngestionOutcome], None]


def _now() -> datetime:
    return datetime.now(UTC)


class IngestionService:
    """Runs at most one ingestion job at a time and exposes its status."""

    def __init__(
        self,
        *,
        runner: IngestionRunner,
        list_stages: StageLister,
        on_success: SuccessCallback | None = None,
    ) -> None:
        self._runner = runner
        self._list_stages = list_stages
        self._on_success = on_success
        self._lock = threading.Lock()
        self._job = IngestionJob()
        self._stages: list[str] | None = None

    def stages(self) -> list[str]:
        """Return the reference stage tags, reading them once until a run succeeds."""
        if self._stages is None:
            self._stages = self._list_stages()
        return self._stages

    def status(self) -> IngestionJob:
        return self._job

    def start(self, step_id: str) -> IngestionJob:
        """Validate the stage and start the background run.

        Raises ``UnknownStageError`` for a stage the source does not have,
        ``StageListUnavailable`` when the tags cannot be read, and
        ``IngestionAlreadyRunning`` while another run is active.
        """
        if step_id not in self.stages():
            raise UnknownStageError(f"Stage '{step_id}' is not available in the reference source.")
        if not self._lock.acquire(blocking=False):
            raise IngestionAlreadyRunning(self._job.step_id or step_id)
        self._job = IngestionJob(status=IngestionStatus.RUNNING, step_id=step_id, started_at=_now())
        threading.Thread(
            target=self._run,
            args=(step_id,),
            name=f"ingestion-{step_id}",
            daemon=True,
        ).start()
        return self._job

    def _run(self, step_id: str) -> None:
        try:
            outcome = self._runner(
                step_id, lambda message: logger.info("ingestion %s: %s", step_id, message)
            )
            if self._on_success is not None:
                self._on_success(outcome)
        except Exception as error:
            logger.exception("ingestion failed for %s", step_id)
            self._job = self._job.model_copy(
                update={
                    "status": IngestionStatus.FAILED,
                    "error": _error_message(error),
                    "finished_at": _now(),
                }
            )
        else:
            self._stages = None
            self._job = self._job.model_copy(
                update={
                    "status": IngestionStatus.SUCCESS,
                    "snapshot_id": outcome.snapshot_id,
                    "entity_count": outcome.entity_count,
                    "relationship_count": outcome.relationship_count,
                    "finished_at": _now(),
                }
            )
        finally:
            self._lock.release()


def _error_message(error: Exception) -> str:
    message = " ".join(str(error).splitlines()).strip()
    return message or error.__class__.__name__


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def _default_config_path() -> Path:
    """The git-ignored local config if present, else the committed default.

    Resolved from this package's location, not the working directory, so the
    backend finds the pipeline config whether it runs from backend/ or a container.
    """
    local = PIPELINE_CONFIG_DIR / "reference-source.local.yaml"
    return local if local.is_file() else PIPELINE_CONFIG_DIR / "reference-source.yaml"


def _base_config(config_path: Path | None) -> ReferenceSourceConfig:
    """The reference config, with container overrides from INGESTION_* variables."""
    config = load_config(config_path or _default_config_path())
    updates: dict[str, object] = {}
    if source := os.environ.get("INGESTION_SOURCE", "").strip():
        updates["source"] = source
    if workspace := _env_path("INGESTION_WORKSPACE"):
        updates["workspace"] = workspace
    return config.model_copy(update=updates)


def _stage_config(step_id: str, config_path: Path | None) -> ReferenceSourceConfig:
    return _base_config(config_path).model_copy(update={"stage": step_id, "components": []})


def _check_ssh_agent(source: str) -> None:
    """Name the missing agent instead of surfacing Git's publickey error."""
    if not source.startswith("ssh://"):
        return
    socket_path = os.environ.get("SSH_AUTH_SOCK", "").strip()
    if socket_path and not stat.S_ISSOCK(_mode(Path(socket_path))):
        raise StageListUnavailable(
            "No SSH agent is forwarded to the backend. Load a GitHub key with ssh-add, "
            "set SUNSETTRACKER_SSH_AUTH_SOCK to the agent socket and restart the stack. "
            "See SETUP.md."
        )


def _mode(path: Path) -> int:
    try:
        return path.stat().st_mode
    except OSError:
        return 0


def list_stage_tags(source: str) -> list[str]:
    """Read ``step-*`` tags from the reference source without cloning it."""
    _check_ssh_agent(source)
    try:
        completed = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", source],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=60,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError:
        raise StageListUnavailable("git was not found on PATH.") from None
    except subprocess.TimeoutExpired:
        raise StageListUnavailable("Reading the reference stage tags timed out.") from None
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip()
        raise StageListUnavailable(
            f"Could not read the reference stage tags: {detail or error}"
        ) from error
    tags = {line.rsplit("/", 1)[-1] for line in completed.stdout.splitlines() if line.strip()}
    return sorted(tag for tag in tags if tag.startswith(STAGE_TAG_PREFIX))


def create_stage_lister() -> StageLister:
    def list_stages() -> list[str]:
        try:
            source = _base_config(None).source
        except ConfigError as error:
            raise StageListUnavailable(str(error)) from error
        return list_stage_tags(source)

    return list_stages


@contextmanager
def _checkout_lock(workspace: Path) -> Generator[None]:
    """Serialize checkout and Graphify reads across processes on POSIX."""
    workspace.mkdir(parents=True, exist_ok=True)
    with (workspace / ".lock").open("a") as lock_file:
        try:
            import fcntl
        except ImportError:
            yield
            return
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _publish_run(run_directory: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("snapshot-identity.json", "sources.jsonl"):
        shutil.copyfile(run_directory / name, destination / name)


def create_ingestion_runner(
    *,
    config_path: Path | None = None,
    output_dir: Path | None = None,
    graph_run_dir: Path | None = None,
) -> IngestionRunner:
    """Build the runner that executes the real pipeline for one stage.

    Publishes the run's source export to ``graph_run_dir`` only when it is set,
    so an unset GRAPH_RUN_DIR never writes into the working directory.
    """

    def run(step_id: str, progress: Callable[[str], None]) -> IngestionOutcome:
        config = _stage_config(step_id, config_path)
        output = output_dir or _env_path("INGESTION_OUTPUT_DIR") or DEFAULT_OUTPUT_DIR
        with _checkout_lock(config.workspace):
            result = ingest_step(config, output, progress=progress)
        if graph_run_dir is not None:
            _publish_run(result.run_directory, graph_run_dir)
        return IngestionOutcome(
            step_id=step_id,
            snapshot_id=result.snapshot_id,
            entity_count=result.entity_count,
            relationship_count=result.relationship_count,
        )

    return run
