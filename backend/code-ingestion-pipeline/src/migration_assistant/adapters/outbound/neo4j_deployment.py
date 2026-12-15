"""Deployment wiring Neo4j persistence adapter (#181).

Reuses ``Neo4jGraphStore`` and shared anchor models (``SNAPSHOT``, ``COMPONENT``,
``COMPONENT_STATE``, ``FILE``, ``EVIDENCE``) to persist snapshot-scoped deployment
nodes/services, ``HOSTS``/``USES`` wiring, conflicting port diagnostics, and
config ``Evidence`` additively (``replace_props=False``).
"""

from __future__ import annotations

from neo4j import Driver

from migration_assistant.adapters.outbound.neo4j_models import (
    COMPONENT,
    COMPONENT_STATE,
    EVIDENCE,
    FILE,
    SNAPSHOT,
)
from migration_assistant.adapters.outbound.neo4j_store import Neo4jGraphStore

SHARED_ANCHORS = (SNAPSHOT, COMPONENT, COMPONENT_STATE, FILE, EVIDENCE)


class Neo4jDeploymentWriter:
    """Domain writer for deployment wiring facts (#181)."""

    def __init__(
        self,
        driver: Driver,
        *,
        database: str = "neo4j",
        store: Neo4jGraphStore | None = None,
    ) -> None:
        self.driver = driver
        self._store = store or Neo4jGraphStore(driver, database=database)
