"""Route-level migration status with role-labelled, commit-pinned citations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from shared_contracts.source_span import SourceSpan

# Roles let consumers such as arc42 views pick deployment or handler sources
# without inferring their meaning from file paths.
RouteEvidenceRole = Literal[
    "launch_script",
    "build_mapping",
    "compose_service",
    "proxy_config",
    "proxy_upstream",
    "proxy_route",
    "route_handler",
]
RouteTransitionStatus = Literal["unchanged", "target_changed", "unknown"]


class _RouteModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, frozen=True, extra="forbid"
    )


class RouteEvidence(_RouteModel):
    """One source range and the part it plays in resolving a route target."""

    role: RouteEvidenceRole
    source_span: SourceSpan


class ConfiguredRouteTarget(_RouteModel):
    """A target resolved from the active wiring in a stage, not handler code alone."""

    step_id: str = Field(min_length=1)
    route: str = Field(min_length=1)
    component: str = Field(min_length=1)
    evidence: tuple[RouteEvidence, ...] = Field(min_length=1)


class RouteTransition(_RouteModel):
    """A route-level result; it makes no claim that a component was decommissioned."""

    route: str
    earlier_step: str
    later_step: str
    status: RouteTransitionStatus
    earlier_targets: tuple[ConfiguredRouteTarget, ...]
    later_targets: tuple[ConfiguredRouteTarget, ...]
