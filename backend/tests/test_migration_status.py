import pytest
from pydantic import ValidationError

from app.migration_status import compare_route_targets
from shared_contracts.route_transitions import ConfiguredRouteTarget, RouteEvidence, RouteTransition
from shared_contracts.schema import validate_project_contract
from shared_contracts.source_span import SourceSpan

ROUTE = "/CustomerOrderServicesWeb/jaxrs/Product"


def target(step: str, component: str, route: str = ROUTE) -> ConfiguredRouteTarget:
    return ConfiguredRouteTarget(
        step_id=step,
        route=route,
        component=component,
        evidence=(
            RouteEvidence(
                role="proxy_route",
                source_span=SourceSpan(
                    repo_id="proxy",
                    commit_sha=("a" if step == "step-05" else "b") * 40,
                    path="nginx.conf",
                    start_line=10,
                    end_line=12,
                ),
            ),
        ),
    )


def test_target_change_keeps_both_stage_citations() -> None:
    earlier = target("step-05", "monolith")
    later = target("step-06", "catalog-service")
    result = compare_route_targets(
        ROUTE,
        "step-05",
        "step-06",
        [
            earlier,
            later,
            target("step-06", "monolith", route="/orders"),
            target("step-04a", "preview"),
        ],
    )
    assert result.status == "target_changed"
    assert result.earlier_targets == (earlier,)
    assert result.later_targets == (later,)


def test_changed_source_commit_does_not_imply_changed_target() -> None:
    result = compare_route_targets(
        ROUTE, "step-05", "step-06", [target("step-05", "monolith"), target("step-06", "monolith")]
    )
    assert result.status == "unchanged"


@pytest.mark.parametrize(
    "later_targets",
    [[], [target("step-06", "catalog-service"), target("step-06", "monolith")]],
)
def test_missing_or_conflicting_targets_do_not_claim_migration(
    later_targets: list[ConfiguredRouteTarget],
) -> None:
    result = compare_route_targets(
        ROUTE, "step-05", "step-06", [target("step-05", "monolith"), *later_targets]
    )
    assert result.status == "unknown"
    assert result.later_targets == tuple(later_targets)


def test_target_requires_pinned_evidence() -> None:
    with pytest.raises(ValidationError, match="evidence"):
        ConfiguredRouteTarget(step_id="step-05", route=ROUTE, component="monolith", evidence=())


def test_transition_json_round_trips_through_the_project_contract() -> None:
    transition = compare_route_targets(
        ROUTE, "step-05", "step-06", [target("step-05", "monolith"), target("step-06", "catalog")]
    )
    payload = transition.model_dump(mode="json", by_alias=True)
    assert payload["laterTargets"][0]["evidence"][0]["role"] == "proxy_route"
    restored = validate_project_contract(payload)
    assert isinstance(restored, RouteTransition)
    assert restored == transition
