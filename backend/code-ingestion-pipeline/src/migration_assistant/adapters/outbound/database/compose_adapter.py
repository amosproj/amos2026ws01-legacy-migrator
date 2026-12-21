"""Docker Compose datastore container discovery adapter (#183)."""

from __future__ import annotations

from collections.abc import Sequence

from migration_assistant.adapters.outbound.database.syntax_parsers import PyYamlComposeParser
from migration_assistant.application.ports.database_extraction import (
    ComposeConfigParser,
    ComposeDatastoreAdapter,
)
from migration_assistant.domain.database import (
    ComposeDatastoreService,
    DatabaseRulesCatalog,
    NormalizedSourceFile,
)


class DockerComposeDatastoreAdapter(ComposeDatastoreAdapter):
    """Discovers datastore containers and DB env bindings from active Docker Compose files."""

    adapter_name = "docker-compose"

    def __init__(self, compose_parser: ComposeConfigParser | None = None) -> None:
        self._parser = compose_parser or PyYamlComposeParser()

    def extract_compose_datastores(
        self,
        sources: Sequence[NormalizedSourceFile],
        *,
        rules: DatabaseRulesCatalog,
        allowed_compose_paths: set[str] | None = None,
    ) -> list[ComposeDatastoreService]:
        prefixes = rules.docker_compose.file_prefixes
        services: list[ComposeDatastoreService] = []
        for src in sources:
            is_compose_name = any(pref in src.name for pref in prefixes) and src.name.endswith(
                (".yml", ".yaml")
            )
            if not is_compose_name:
                continue
            if allowed_compose_paths is not None and src.path not in allowed_compose_paths:
                continue
            services.extend(
                self._parser.parse_datastores(
                    src.content,
                    repo_id=src.repo_id,
                    commit_sha=src.commit_sha,
                    path=src.path,
                    rules=rules,
                )
            )
        return services
