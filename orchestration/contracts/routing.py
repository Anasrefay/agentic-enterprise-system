
from typing import Protocol

from orchestration.contracts.plan_node import PlanNode
from routing.route_decision import RouteDecision


class RoutingPolicy(Protocol):
    """
    Defines the interface for routing decisions.

    This is only a contract, not the actual routing implementation.
    The actual routing logic will be implemented separately by M2.
    It must provide a decide() method that receives a PlanNode
    and returns a RouteDecision.

    The orchestration layer will use this interface without
    depending on the internal routing logic.
    """
    def decide(self, node: PlanNode) -> RouteDecision:
        ...