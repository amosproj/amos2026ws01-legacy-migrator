"""Determine whether a route's configured target changes between two stages."""

from collections.abc import Iterable

from shared_contracts.route_transitions import (
    ConfiguredRouteTarget,
    RouteTransition,
    RouteTransitionStatus,
)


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
    status: RouteTransitionStatus = "unknown"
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
