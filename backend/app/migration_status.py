"""Determine whether a route's configured target changes between two stages."""

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from shared_contracts.source_span import SourceSpan


class ConfiguredRouteTarget(BaseModel):
    """A target resolved from the active wiring in a stage, not handler code alone."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    step_id: str = Field(min_length=1)
    route: str = Field(min_length=1)
    component: str = Field(min_length=1)
    evidence: tuple[SourceSpan, ...] = Field(min_length=1)


class RouteTransition(BaseModel):
    """A route-level result; it makes no claim that a component was decommissioned."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    route: str
    earlier_step: str
    later_step: str
    status: Literal["unchanged", "target_changed", "unknown"]
    earlier_targets: tuple[ConfiguredRouteTarget, ...]
    later_targets: tuple[ConfiguredRouteTarget, ...]


def compare_route_targets(
    route: str,
    earlier_step: str,
    later_step: str,
    targets: Iterable[ConfiguredRouteTarget],
) -> RouteTransition:
    """Compare resolved targets. Callers must omit scopes with incomplete routing evidence."""
    if earlier_step == later_step:
        raise ValueError("A route transition requires two different stages.")
    earlier = []
    later = []
    for target in targets:
        if target.route != route:
            continue
        if target.step_id == earlier_step:
            earlier.append(target)
        elif target.step_id == later_step:
            later.append(target)
    before = {target.component for target in earlier}
    after = {target.component for target in later}
    status: Literal["unchanged", "target_changed", "unknown"] = "unknown"
    if len(before) == len(after) == 1:
        status = "unchanged" if before == after else "target_changed"
    return RouteTransition(
        route=route,
        earlier_step=earlier_step,
        later_step=later_step,
        status=status,
        earlier_targets=tuple(earlier),
        later_targets=tuple(later),
    )
