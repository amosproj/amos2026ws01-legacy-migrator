"""Proxy and HTTP connection Neo4j persistence adapter (#182).

Reuses ``Neo4jGraphStore`` and shared anchor models (``SNAPSHOT``, ``COMPONENT``,
``COMPONENT_STATE``, ``FILE``, ``EVIDENCE``, ``OBSERVATION``) to persist HTTP
routes, proxy upstream bindings, unresolved endpoints, and ``PROVIDES``/``USES``/
``CALLS`` edges additively (``replace_props=False``).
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


class Neo4jHttpWriter:
    """Domain writer for proxy and HTTP connection facts (#182)."""

    def __init__(
        self,
        driver: Driver,
        *,
        database: str = "neo4j",
        store: Neo4jGraphStore | None = None,
    ) -> None:
        self.driver = driver
        self._store = store or Neo4jGraphStore(driver, database=database)
