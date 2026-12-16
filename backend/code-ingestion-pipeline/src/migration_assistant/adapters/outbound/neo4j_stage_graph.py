"""Read one migration stage's persisted snapshot from Neo4j (read-only, #161).

A stage is found as ``(:Stage {step_id})-[:SELECTS_SNAPSHOT]->(:Snapshot)``. All
reads of one call run in a single read transaction (``READ_ACCESS`` +
``execute_read``), so Neo4j rejects any write and the parts read belong together.

This module only adds reads; it reuses ``load_entities`` and
``load_relationships`` from ``neo4j_observations`` unchanged by giving them a
store that queries inside the current transaction.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, LiteralString, cast

from neo4j import READ_ACCESS, Driver, ManagedTransaction

from migration_assistant.adapters.outbound.neo4j_models import (
    EXTRACTION_RUN,
    FILE,
    RECORDED_BY,
    SELECTS_SNAPSHOT,
    SNAPSHOT,
    STAGE,
)
from migration_assistant.adapters.outbound.neo4j_observations import (
    EntityFact,
    load_entities,
    load_relationships,
)
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore
from shared_contracts.graph_keys import GraphKey
from shared_contracts.records import RelationshipFact

# Run IDs of ingestion runs are their output folder names, <UTC timestamp>-<suffix>,
# e.g. 20261128T122354Z-4ub8fsl1, so they sort by time. Others (placeholders such
# as snapshot-run:<id> or reconciled:<id>) carry no time.
TIMESTAMPED_RUN_ID = re.compile(r"^\d{8}T\d{6}Z-")


class StageNotLoaded(Exception):
    """No Stage with this step_id selects a snapshot."""

    def __init__(self, step_id: str) -> None:
        super().__init__(f"stage {step_id} is not loaded in the graph")
        self.step_id = step_id


class AmbiguousStage(Exception):
    """A stage selects several snapshots and no newest run decides between them."""

    def __init__(self, step_id: str, snapshot_ids: Sequence[str]) -> None:
        super().__init__(
            f"stage {step_id} selects {len(snapshot_ids)} snapshots and the newest run "
            "cannot be decided"
        )
        self.step_id = step_id
        self.snapshot_ids = list(snapshot_ids)


@dataclass(frozen=True)
class StageSnapshot:
    """One snapshot a stage selects, with the IDs of the runs that recorded it."""

    snapshot_id: str
    run_ids: tuple[str, ...]

    @property
    def newest_run_id(self) -> str | None:
        """The newest timestamped run ID, or ``None`` if no run carries a time."""
        timestamped = [run for run in self.run_ids if TIMESTAMPED_RUN_ID.match(run)]
        return max(timestamped, default=None)


@dataclass(frozen=True)
class StageGraph:
    """Everything persisted for one stage's selected snapshot."""

    step_id: str
    snapshot_id: str
    snapshot_identity_json: str | None
    files: list[dict[str, Any]]
    entities: dict[str, EntityFact]
    relationships: dict[str, RelationshipFact]


def choose_snapshot(step_id: str, snapshots: Sequence[StageSnapshot]) -> StageSnapshot:
    """Pick the snapshot of a stage: the only one, or the one with the newest run.

    Raises ``StageNotLoaded`` for none and ``AmbiguousStage`` when several exist and
    one of them has no timestamped run or two share the newest run ID.
    """
    if not snapshots:
        raise StageNotLoaded(step_id)
    if len(snapshots) == 1:
        return snapshots[0]
    newest = [(snapshot.newest_run_id, snapshot) for snapshot in snapshots]
    if any(run_id is None for run_id, _ in newest):
        raise AmbiguousStage(step_id, [snapshot.snapshot_id for snapshot in snapshots])
    newest.sort(key=lambda item: cast(str, item[0]), reverse=True)
    if newest[0][0] == newest[1][0]:
        raise AmbiguousStage(step_id, [snapshot.snapshot_id for snapshot in snapshots])
    return newest[0][1]


class _TransactionStore(Neo4jGraphStore):
    """A store whose reads run inside one given (read) transaction."""

    def __init__(self, tx: ManagedTransaction) -> None:  # no driver: only reads via tx
        self._tx = tx

    def query_all(self, query: LiteralString, **params: Any) -> list[Any]:
        return list(self._tx.run(query, **params))


def find_stage_snapshots(tx: ManagedTransaction, step_id: str) -> list[StageSnapshot]:
    """Return every snapshot that a Stage with this step_id selects."""
    snap_k, run_k, step_k = GraphKey.SNAPSHOT_ID, GraphKey.RUN_ID, GraphKey.STEP_ID
    query = cast(
        LiteralString,
        f"MATCH (:{STAGE.label} {{{step_k}: $step_id}})"
        f"-[:{SELECTS_SNAPSHOT.rel_type}]->(s:{SNAPSHOT.label}) "
        f"OPTIONAL MATCH (s)-[:{RECORDED_BY.rel_type}]->(er:{EXTRACTION_RUN.label}) "
        f"WITH s.{snap_k} AS snapshot_id, collect(DISTINCT er.{run_k}) AS run_ids "
        "RETURN snapshot_id, run_ids ORDER BY snapshot_id",
    )
    return [
        StageSnapshot(row["snapshot_id"], tuple(sorted(row["run_ids"])))
        for row in tx.run(query, step_id=step_id)
    ]


def read_snapshot_identity_json(tx: ManagedTransaction, snapshot_id: str) -> str | None:
    """Return the stored SnapshotIdentity JSON, or ``None`` if it was not stored."""
    snap_k, ident_k = GraphKey.SNAPSHOT_ID, GraphKey.SNAPSHOT_IDENTITY_JSON
    query = cast(
        LiteralString,
        f"MATCH (s:{SNAPSHOT.label} {{{snap_k}: $snapshot_id}}) RETURN s.{ident_k} AS identity",
    )
    record = tx.run(query, snapshot_id=snapshot_id).single()
    return None if record is None else record["identity"]


def read_snapshot_files(tx: ManagedTransaction, snapshot_id: str) -> list[dict[str, Any]]:
    """Return the properties of every File node of a snapshot.

    Files are matched by ``snapshot_id`` directly, not through
    ``CodeGraph-[:HAS_FILE]->``, so files of a component without a CodeGraph are
    included too.
    """
    snap_k, repo_k, path_k = GraphKey.SNAPSHOT_ID, GraphKey.REPO_ID, GraphKey.PATH
    query = cast(
        LiteralString,
        f"MATCH (f:{FILE.label} {{{snap_k}: $snapshot_id}}) "
        f"RETURN properties(f) AS file ORDER BY f.{repo_k}, f.{path_k}",
    )
    return [dict(row["file"]) for row in tx.run(query, snapshot_id=snapshot_id)]


def _read_stage_graph(tx: ManagedTransaction, step_id: str) -> StageGraph:
    snapshot = choose_snapshot(step_id, find_stage_snapshots(tx, step_id))
    store = _TransactionStore(tx)
    return StageGraph(
        step_id=step_id,
        snapshot_id=snapshot.snapshot_id,
        snapshot_identity_json=read_snapshot_identity_json(tx, snapshot.snapshot_id),
        files=read_snapshot_files(tx, snapshot.snapshot_id),
        entities=load_entities(store, snapshot.snapshot_id),
        relationships=load_relationships(store, snapshot.snapshot_id),
    )


def load_stage_graph(driver: Driver, step_id: str, *, database: str = "neo4j") -> StageGraph:
    """Read the snapshot a stage selects, in one read-only transaction.

    Raises ``StageNotLoaded`` or ``AmbiguousStage`` (see ``choose_snapshot``);
    driver and database errors pass through unchanged for the caller to map.
    """
    with driver.session(database=database, default_access_mode=READ_ACCESS) as session:
        return session.execute_read(_read_stage_graph, step_id)
