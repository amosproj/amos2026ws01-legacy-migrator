"""Shared graph property and identity key glossary across ingestion, Neo4j, and queries."""

from __future__ import annotations

from enum import StrEnum


class GraphKey(StrEnum):
    """Canonical snake_case property and identity keys persisted in the knowledge graph."""

    PROJECT_ID = "project_id"
    STAGE_KEY = "stage_key"
    STAGE_ID = "stage_id"
    STEP_ID = "step_id"
    ORDINAL = "ordinal"
    UMBRELLA_REF = "umbrella_ref"
    UMBRELLA_COMMIT_SHA = "umbrella_commit_sha"

    SNAPSHOT_ID = "snapshot_id"
    ANALYSIS_ID = "analysis_id"
    SOURCE_SNAPSHOT_ID = "source_snapshot_id"
    RUN_ID = "run_id"

    REPO_ID = "repo_id"
    COMPONENT_STATE_ID = "component_state_id"
    COMMIT_ID = "commit_id"
    COMMIT_SHA = "commit_sha"
    FILE_ID = "file_id"
    EVIDENCE_ID = "evidence_id"
    OBSERVATION_ID = "observation_id"
    RECORD_ID = "record_id"
    RECORD_TYPE = "record_type"

    KEY = "key"
    NAME = "name"
    PATH = "path"
    KIND = "kind"
    LOCATOR = "locator"
    REF = "ref"
    ORIGIN = "origin"
    MIGRATION_ROLE = "migration_role"
    SOURCE = "source"
    PUBLIC_URL = "public_url"
    GITHUB_URL = "github_url"
    LANGUAGE = "language"
    SIZE_BYTES = "size_bytes"
    CONTENT_SHA256 = "content_sha256"

    EXTRACTION_STATUS = "extraction_status"
    COVERAGE_STATUS = "coverage_status"
    MISSING_CONTEXT = "missing_context"
    SCHEMA_VERSION = "schema_version"
    STATUS = "status"

    EXTRACTOR_NAME = "extractor_name"
    EXTRACTOR_VERSION = "extractor_version"
    EXTRACTOR_SET_DIGEST = "extractor_set_digest"
    EXTRACTION_CONFIG_DIGEST = "extraction_config_digest"
    EXTRACTION_CONFIG_JSON = "extraction_config_json"
    EXTRACTORS_JSON = "extractors_json"
    SNAPSHOT_IDENTITY_JSON = "snapshot_identity_json"

    SYMBOL_COUNT = "symbol_count"
    UNRESOLVED_SYMBOL_COUNT = "unresolved_symbol_count"
    SELECTED_FILE_COUNT = "selected_file_count"
    COVERED_FILE_COUNT = "covered_file_count"
    UNCOVERED_FILE_COUNT = "uncovered_file_count"
    SKIPPED_FILE_COUNT = "skipped_file_count"
    ENTITY_COUNT = "entity_count"
    EXTERNAL_SYMBOL_COUNT = "external_symbol_count"
    RELATIONSHIP_COUNT = "relationship_count"
    RELATIONSHIP_ISSUE_COUNT = "relationship_issue_count"
    HANDOFF_ISSUE_COUNT = "handoff_issue_count"
    MEMBER_OBSERVATION_COUNT = "member_observation_count"
    FILE_OBSERVATION_COUNT = "file_observation_count"

    LOADED_BY_LANGUAGE_JSON = "loaded_by_language_json"
    SKIPPED_BY_REASON_JSON = "skipped_by_reason_json"
    FAILED_SOURCES_JSON = "failed_sources_json"
    UNCOVERED_FILES_JSON = "uncovered_files_json"

    START_LINE = "start_line"
    END_LINE = "end_line"
    START_COLUMN = "start_column"
    END_COLUMN = "end_column"
    SOURCE_FILE = "source_file"
    SPAN_PREFIX = "span_"
    ORIGINAL_EDGE_JSON = "original_edge_json"


__all__ = ["GraphKey"]
