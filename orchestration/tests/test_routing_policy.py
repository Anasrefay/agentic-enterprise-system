
from unittest.mock import patch

from orchestration.integrations.routing_policy import RoutingPolicyAdapter
from routing.route_decision import RouteDecision


def test_policy_delegates():
    expected = RouteDecision(
        task_id="task_1",
        task_category="query",
        risk_level="low",
        selected_model="gpt",
        requires_verification=False,
        requires_human_approval=False,
        reason="Read-only query",
    )

    with patch(
        "orchestration.integrations.routing_policy.make_decision",
        return_value=expected,
    ) as mocked_decision:
        policy = RoutingPolicyAdapter()
        result = policy.decide(None)

    mocked_decision.assert_called_once_with(None)
    assert result == expected
