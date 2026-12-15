"""Request/response models for the query API (ticket #24).

``POST /api/chat`` receives ``{query, conversation_id?}`` and answers with a
newline-delimited JSON stream (see ``main.py``): a ``sources`` event first,
then ``content`` text deltas, or an ``error`` event on failure.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from .contracts import GraphNodeType, RelationshipType, SourceSpan, SymbolQueryResult

__all__ = [
    "ChatRequest",
    "ComparisonRequest",
    "DiffFile",
    "DiffRequest",
    "DiffResponse",
    "GraphNodeType",
    "HealthResponse",
    "RelationshipType",
    "Repository",
    "SourceSpan",
    "SymbolQueryResult",
]

QueryText = Annotated[str, Field(min_length=1, max_length=32_000)]
# Also keeps the stage usable as a single folder name (no "/" or "..").
StageId = Annotated[str, Field(pattern=r"^step-[a-z0-9-]+$", max_length=50)]


class ChatRequest(BaseModel):
    """A user query submitted by the frontend."""

    query: QueryText
    conversation_id: Annotated[str | None, Field(max_length=200)] = None
    step_id: StageId | None = None


class ComparisonRequest(BaseModel):
    """Two analyzed stages to compare, sent as ``{earlierStage, laterStage}``."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    earlier_stage: StageId
    later_stage: StageId

    @model_validator(mode="after")
    def _distinct_stages(self) -> "ComparisonRequest":
        if self.earlier_stage == self.later_stage:
            raise ValueError("earlierStage and laterStage must be different stages")
        return self


class HealthResponse(BaseModel):
    """Service liveness info; any 2xx counts as 'connected' for the frontend."""

    status: str
    service: str
    version: str
    model: str


class IngestionRequest(BaseModel):
    """Start an on-demand ingestion of one reference stage."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    step_id: Annotated[str, Field(pattern=r"^step-[a-z0-9-]+$", max_length=50)]


class IngestionStatusResponse(BaseModel):
    """Current ingestion job state for the frontend to poll."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    status: Literal["idle", "running", "success", "failed"]
    step_id: str | None = None
    snapshot_id: str | None = None
    entity_count: int | None = None
    relationship_count: int | None = None
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class StageListResponse(BaseModel):
    """Reference stages available for ingestion."""

    stages: list[str]


class Repository(BaseModel):
    """Repository entry for the frontend repository picker.

    Serialized in camelCase (``fullName``, ``providerLabel``, ...) because the
    frontend ``Repository`` type uses camelCase field names.
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    provider: str
    provider_label: str
    full_name: str
    description: str | None = None
    default_branch: str
    branches: list[str] = Field(default_factory=list)
    is_private: bool


class DiffRequest(BaseModel):
    """A repository revision comparison requested by the frontend."""

    repository: Annotated[str, Field(min_length=1, max_length=500)]
    provider: Literal["github", "gitlab", "bitbucket"]
    base: Annotated[str, Field(min_length=1, max_length=200)]
    head: Annotated[str, Field(min_length=1, max_length=200)]


class DiffFile(BaseModel):
    """A changed file explanation in a repository comparison."""

    path: str
    status: Literal["modified", "added", "deleted"]
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    explanation: str
    patch: str


class DiffResponse(BaseModel):
    """Structured migration-risk summary for a repository comparison."""

    summary: str
    risk: Literal["low", "medium", "high"]
    files: list[DiffFile] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
