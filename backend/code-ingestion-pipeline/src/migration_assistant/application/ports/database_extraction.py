"""Abstract Hexagonal ports for database syntax parsers and framework adapters (#183).

New framework stacks (such as Quarkus/Jakarta NoSQL or Spring Data) plug into
``DatabaseAccessExtractor`` by implementing ``DatabaseBindingAdapter`` and/or
``DatabaseAccessAdapter`` without altering core resolution or Neo4j persistence.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence

from migration_assistant.domain.database import (
    AnalyzedQuery,
    CandidateDatastoreBinding,
    ComponentAccessInput,
    ComponentAccessOutput,
    ComponentBindingInput,
    ComposeDatastoreService,
    DatabaseRulesCatalog,
    JpaEntityMeta,
    JpqlResolution,
    KeyValueEntry,
    NormalizedSourceFile,
    XmlElement,
)


class SqlQueryParser(ABC):
    """Abstract port for SQL statement splitting and semantic table analysis.

    ``analyze_sql`` distinguishes between:
    - ``None``: no database access (e.g., comments, control statements, scalar ``SELECT 1``).
    - ``AnalyzedQuery(access_kind="unknown", ...)``: unparseable or ambiguous database access
      that must be preserved as an unknown access fact rather than dropped silently.
    """

    @abstractmethod
    def split_script(self, content: str) -> list[tuple[str, int, int]]:
        """Split a multi-statement SQL script into (statement_text, start_line, end_line)."""

    @abstractmethod
    def analyze_sql(self, sql: str, *, is_script_file: bool = False) -> AnalyzedQuery | None:
        """Classify one SQL statement into read/write/init/unknown and extract physical tables.

        Returns ``None`` when the statement performs no database access (comment, control
        statement, or scalar query such as ``SELECT 1``). Returns
        ``AnalyzedQuery(access_kind="unknown", ...)`` for unparseable or ambiguous DB access.
        """


class JpqlQueryParser(ABC):
    """Abstract port for semantic JPQL query analysis against mapped JPA entities."""

    @abstractmethod
    def analyze_jpql(
        self,
        jpql: str,
        entities_by_name: Mapping[str, JpaEntityMeta],
    ) -> JpqlResolution:
        """Resolve JPQL SELECT/FROM/UPDATE/DELETE against mapped entities and join tables."""


class KeyValueConfigParser(ABC):
    """Abstract port for line-preserving key/value configuration parsers (.properties, .env)."""

    @abstractmethod
    def parse(self, content: str) -> list[KeyValueEntry]:
        """Parse key/value entries while ignoring comments and tracking 1-based line ranges."""


class XmlConfigParser(ABC):
    """Abstract port for comment-safe, line-preserving XML configuration parsers."""

    @abstractmethod
    def parse(self, content: str) -> XmlElement | None:
        """Parse XML ignoring <!-- ... --> comments while preserving 1-based line spans."""


class ComposeConfigParser(ABC):
    """Abstract port for line-preserving Docker Compose datastore service parsers."""

    @abstractmethod
    def parse_datastores(
        self,
        content: str,
        *,
        repo_id: str,
        commit_sha: str,
        path: str,
        rules: DatabaseRulesCatalog,
    ) -> list[ComposeDatastoreService]:
        """Extract datastore container definitions and database env hints from Compose YAML."""


class ComposeDatastoreAdapter(ABC):
    """Abstract port for discovering active container datastores from deployment descriptors."""

    adapter_name: str

    @abstractmethod
    def extract_compose_datastores(
        self,
        sources: Sequence[NormalizedSourceFile],
        *,
        rules: DatabaseRulesCatalog,
        allowed_compose_paths: set[str] | None = None,
    ) -> list[ComposeDatastoreService]:
        """Discover datastore services across active deployment files."""


class DatabaseBindingAdapter(ABC):
    """Abstract port for extracting component datastore configuration bindings."""

    adapter_name: str

    @abstractmethod
    def extract_bindings(self, ctx: ComponentBindingInput) -> list[CandidateDatastoreBinding]:
        """Extract resolved, unresolved, ambiguous, or unsupported datastore bindings."""


class DatabaseAccessAdapter(ABC):
    """Abstract port for extracting entity/table mappings and classified database operations."""

    adapter_name: str

    @abstractmethod
    def extract_access(self, ctx: ComponentAccessInput) -> ComponentAccessOutput:
        """Extract entity mappings and read/write/mapping_only/init/unknown operations."""
