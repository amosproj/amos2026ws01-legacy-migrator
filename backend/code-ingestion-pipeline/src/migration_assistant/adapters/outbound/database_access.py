"""Public outbound entrypoint delegating to the Hexagonal DatabaseAccessExtractor (#183)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from migration_assistant.adapters.outbound.database import create_default_database_extractor
from migration_assistant.application.database_extractor import (
    DATABASE_EXTRACTOR,
    DatabaseAccessExtractor,
    EntityFact,
)
from migration_assistant.domain.database import DatabaseRulesCatalog
from migration_assistant.domain.sources import SourceFile
from shared_contracts.records import DatabaseAccessGraph


def extract_database_access(
    *,
    snapshot_id: str,
    sources: Sequence[SourceFile | Mapping[str, Any]],
    entities: Mapping[str, EntityFact] | None = None,
    active_compose_paths: Sequence[str] | None = None,
    rules: DatabaseRulesCatalog | None = None,
    extractor: DatabaseAccessExtractor | None = None,
) -> DatabaseAccessGraph:
    """Extract, classify, and resolve database mappings, queries, operations, and datastores."""
    active_extractor = extractor or create_default_database_extractor(rules=rules)
    return active_extractor.extract(
        snapshot_id=snapshot_id,
        sources=sources,
        entities=entities,
        active_compose_paths=active_compose_paths,
    )


__all__ = [
    "DATABASE_EXTRACTOR",
    "DatabaseAccessExtractor",
    "create_default_database_extractor",
    "extract_database_access",
]
