"""Kafka connection Neo4j persistence adapter (#184).

Reuses ``Neo4jGraphStore`` and shared anchor models (``SNAPSHOT``, ``COMPONENT``,
``COMPONENT_STATE``, ``FILE``, ``EVIDENCE``, ``OBSERVATION``) to persist
messaging routes, topic/broker context, and ``PUBLISHES``/``SUBSCRIBES`` links
(including self-subscription and unresolved bindings) additively (``replace_props=False``).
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


class Neo4jKafkaWriter:
    """Domain writer for Kafka messaging connection facts (#184)."""

    def __init__(
        self,
        driver: Driver,
        *,
        database: str = "neo4j",
        store: Neo4jGraphStore | None = None,
    ) -> None:
        self.driver = driver
        self._store = store or Neo4jGraphStore(driver, database=database)
