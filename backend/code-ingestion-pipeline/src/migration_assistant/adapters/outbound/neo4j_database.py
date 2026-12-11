"""Database access Neo4j persistence adapter (#183).

Reuses ``Neo4jGraphStore`` and shared anchor models (``SNAPSHOT``, ``COMPONENT``,
``COMPONENT_STATE``, ``FILE``, ``EVIDENCE``, ``OBSERVATION``) to persist table,
datastore, and schema bindings (distinguishing confirmed reads/writes from
mapping-only or init declarations) additively (``replace_props=False``).
"""

from __future__ import annotations

from neo4j import Driver

from migration_assistant.adapters.outbound.neo4j_models import (
    COMPONENT,
    COMPONENT_STATE,
    EVIDENCE,
    FILE,
    OBSERVATION,
    SNAPSHOT,
)
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore

SHARED_ANCHORS = (SNAPSHOT, COMPONENT, COMPONENT_STATE, FILE, EVIDENCE, OBSERVATION)


class Neo4jDatabaseWriter:
    """Domain writer for database access facts (#183)."""

    def __init__(
        self,
        driver: Driver,
        *,
        database: str = "neo4j",
        store: Neo4jGraphStore | None = None,
    ) -> None:
        self.driver = driver
        self._store = store or Neo4jGraphStore(driver, database=database)
