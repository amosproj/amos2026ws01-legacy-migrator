"""Filesystem and wheel-resource loader for the declarative database rules catalog (#183)."""

from __future__ import annotations

import os
from functools import cache
from importlib.resources import files as package_files
from pathlib import Path

import yaml

from migration_assistant.domain.database import DatabaseRulesCatalog

RULES_PATH_ENV_VAR = "DATABASE_RULES_PATH"
RESOURCE_RELATIVE_PATH = "resources/database-rules.yaml"
DEFAULT_REPO_RULES_PATH = Path(__file__).resolve().parents[5] / "config" / "database-rules.yaml"


@cache
def _cached_rules(resolved_path: Path) -> DatabaseRulesCatalog:
    raw = yaml.safe_load(resolved_path.read_text(encoding="utf-8")) or {}
    return DatabaseRulesCatalog.model_validate(raw)


@cache
def _cached_rules_text(raw_text: str) -> DatabaseRulesCatalog:
    raw = yaml.safe_load(raw_text) or {}
    return DatabaseRulesCatalog.model_validate(raw)


def _candidate_rules_paths() -> tuple[Path, ...]:
    candidates: list[Path] = []
    env_path = os.environ.get(RULES_PATH_ENV_VAR)
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        (
            DEFAULT_REPO_RULES_PATH,
            Path.cwd() / "code-ingestion-pipeline" / "config" / "database-rules.yaml",
            Path.cwd() / "config" / "database-rules.yaml",
        )
    )
    return tuple(candidates)


def load_database_rules(path: Path | None = None) -> DatabaseRulesCatalog:
    """Load and validate the declarative database extraction rule catalog.

    Lookup order:
    1. Explicit ``path`` argument (raises ``FileNotFoundError`` if missing).
    2. ``DATABASE_RULES_PATH`` environment variable.
    3. Bundled wheel package resource ``migration_assistant/resources/database-rules.yaml``.
    4. Repository ``config/database-rules.yaml`` fallback paths.
    """
    if path is not None:
        resolved = path.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(
                f"Database rules catalog not found at explicit path: {resolved}"
            )
        return _cached_rules(resolved)

    searched: list[str] = []

    env_path = os.environ.get(RULES_PATH_ENV_VAR)
    if env_path:
        candidate = Path(env_path)
        searched.append(str(candidate))
        if candidate.is_file():
            return _cached_rules(candidate.resolve())

    resource_ref = package_files("migration_assistant").joinpath(RESOURCE_RELATIVE_PATH)
    searched.append(f"package://migration_assistant/{RESOURCE_RELATIVE_PATH}")
    if resource_ref.is_file():
        return _cached_rules_text(resource_ref.read_text(encoding="utf-8"))

    for candidate in (
        DEFAULT_REPO_RULES_PATH,
        Path.cwd() / "code-ingestion-pipeline" / "config" / "database-rules.yaml",
        Path.cwd() / "config" / "database-rules.yaml",
    ):
        searched.append(str(candidate))
        if candidate.is_file():
            return _cached_rules(candidate.resolve())

    raise FileNotFoundError(f"Database rules catalog not found. Searched: {', '.join(searched)}")
