"""Where ``POST /api/comparison`` gets the data for one analyzed stage (#161).

``load_stage_for`` reads the stage from Neo4j: the snapshot that
``(:Stage {step_id})-[:SELECTS_SNAPSHOT]->`` selects (the newest run if there are
several), its File nodes, symbols and relationships. It builds the same
``StageData`` as ``app.stage_compare.load_stage`` does for a saved run folder, so
the comparison, the API and the frontend do not depend on the source. Saved run
folders are still read by the CLI (``python -m app.stage_compare``), not here.

Connection settings come from the environment: ``NEO4J_URI`` (default
``bolt://localhost:7687``, like the rest of the backend), ``NEO4J_USER`` and
``NEO4J_PASSWORD`` (no defaults). Missing settings or an unreachable or
refusing database raise ``ComparisonSourceUnavailable`` (the API answers 503);
details are logged, never returned.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from neo4j import Driver, GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError

from migration_assistant.adapters.outbound.neo4j_stage_graph import (
    AmbiguousStage,
    StageGraph,
    StageNotLoaded,
    load_stage_graph,
)
from shared_contracts.records import SnapshotIdentity

from .stage_compare import Row, SourceNames, StageData, StageDataError, build_stage_data

logger = logging.getLogger(__name__)

NEO4J_URI_ENV = "NEO4J_URI"
NEO4J_USER_ENV = "NEO4J_USER"
NEO4J_PASSWORD_ENV = "NEO4J_PASSWORD"
DEFAULT_NEO4J_URI = "bolt://localhost:7687"

# Fail fast when Neo4j is down instead of the driver's 30 s retry and 60 s wait.
DRIVER_SETTINGS: dict[str, Any] = {
    "connection_timeout": 5.0,
    "connection_acquisition_timeout": 5.0,
    "max_transaction_retry_time": 0.0,
}

UNREACHABLE = "The graph database is not reachable; the stage comparison is unavailable."

# How problems name the parts of a stage read from the graph.
GRAPH_NAMES = SourceNames(identity="the stored snapshot identity", sources="the graph")


class ComparisonSourceUnavailable(Exception):
    """The comparison data source is not configured or not reachable."""


def _graph_location(stage: str) -> Path:
    """The ``run_dir`` of a stage read from Neo4j: a label, not a server path."""
    return Path("neo4j", stage)


def _connect() -> Driver:
    user = os.environ.get(NEO4J_USER_ENV, "").strip()
    password = os.environ.get(NEO4J_PASSWORD_ENV, "")
    if not user or not password:
        raise ComparisonSourceUnavailable(
            f"Stage comparison is not configured. Set {NEO4J_USER_ENV} and "
            f"{NEO4J_PASSWORD_ENV} (and {NEO4J_URI_ENV} if Neo4j is not at "
            f"{DEFAULT_NEO4J_URI})."
        )
    uri = os.environ.get(NEO4J_URI_ENV, "").strip() or DEFAULT_NEO4J_URI
    try:
        return GraphDatabase.driver(uri, auth=(user, password), **DRIVER_SETTINGS)
    except (DriverError, ValueError) as error:  # e.g. an unsupported URI scheme
        logger.warning("stage comparison: invalid Neo4j settings: %r", error)
        raise ComparisonSourceUnavailable(UNREACHABLE) from error


def _read_graph(stage: str) -> StageGraph:
    location = _graph_location(stage)
    with _connect() as driver:
        try:
            driver.verify_connectivity()
            return load_stage_graph(driver, stage)
        except StageNotLoaded as error:
            raise StageDataError(location, ["stage is not loaded in the graph"]) from error
        except AmbiguousStage as error:
            raise StageDataError(
                location,
                [
                    f"stage selects {len(error.snapshot_ids)} snapshots and the newest run "
                    "cannot be decided"
                ],
            ) from error
        except (DriverError, Neo4jError, OSError) as error:  # down, auth, query failure
            logger.warning("stage comparison: cannot read %s from Neo4j: %r", stage, error)
            raise ComparisonSourceUnavailable(UNREACHABLE) from error
        except (ValueError, KeyError) as error:  # stored nodes that are not valid facts
            logger.warning("stage comparison: invalid stored data for %s: %r", stage, error)
            raise StageDataError(location, ["stored graph data is not valid"]) from error


def _identity(graph: StageGraph, location: Path) -> SnapshotIdentity:
    if graph.snapshot_identity_json is None:
        raise StageDataError(location, ["the snapshot has no stored snapshot identity"])
    try:
        identity = SnapshotIdentity.model_validate_json(graph.snapshot_identity_json)
    except ValueError as error:
        raise StageDataError(location, ["the stored snapshot identity is not valid"]) from error
    if identity.snapshot_id != graph.snapshot_id:
        raise StageDataError(
            location,
            [
                f"the stored snapshot identity names snapshot {identity.snapshot_id}, "
                f"not {graph.snapshot_id}"
            ],
        )
    return identity


def _source_rows(graph: StageGraph) -> Iterator[Row]:
    """File nodes as ``sources.jsonl`` rows; absent values stay absent fields."""
    for file in graph.files:
        if file.get("extraction_status") == "observed_only":
            continue  # seen only in symbol spans, not part of the file inventory
        row = {
            "repoId": file.get("repo_id"),
            "path": file.get("path"),
            "commitSha": file.get("commit_sha"),
            "contentSha256": file.get("content_sha256"),
            "stage": graph.step_id,
        }
        where = f"File {file.get('repo_id')}:{file.get('path')}"
        yield where, {key: value for key, value in row.items() if value is not None}


def stage_data_from_graph(graph: StageGraph) -> StageData:
    """Build ``StageData`` from one stage read from Neo4j.

    Facts are turned back into their JSONL records (``to_record_dict``), which
    also rebuilds the evidence references from the source spans, and then go
    through the same checks as a saved run.
    """
    location = _graph_location(graph.step_id)
    identity = _identity(graph, location)
    entities = (
        (f"observation {fact.observation_id}", fact.to_record_dict())
        for fact in graph.entities.values()
    )
    relationships = (
        (f"relationship {fact.record_id}", fact.to_record_dict())
        for fact in graph.relationships.values()
    )
    try:
        return build_stage_data(
            location, identity, _source_rows(graph), entities, relationships, GRAPH_NAMES
        )
    except ValueError as error:  # to_record_dict validates each record
        logger.warning("stage comparison: invalid stored data for %s: %r", graph.step_id, error)
        raise StageDataError(location, ["stored graph data is not valid"]) from error


def load_stage_for(stage: str) -> StageData:
    """Load the analyzed snapshot of ``stage`` from Neo4j.

    Raises ``ComparisonSourceUnavailable`` when Neo4j is not configured or not
    reachable, and ``StageDataError`` when the stage is not loaded or its data is
    incomplete or inconsistent.
    """
    return stage_data_from_graph(_read_graph(stage))
