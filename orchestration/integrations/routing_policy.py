from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.routing import RoutingPolicy
from orchestration.contracts.step_result import StepResult
from orchestration.contracts.task_state import TaskState

from routing.node_runner import make_decision, model_node_runner
from routing.route_decision import RouteDecision

class RoutingPolicyAdapter:
    """Adapter connecting orchestration to M2 routing."""
    def decide(self, node: PlanNode) -> RouteDecision:
        return make_decision(node)

    async def run_model_node(self,node: PlanNode,state: TaskState,) -> StepResult:
        decision = self.decide(node)

        return await model_node_runner(node,state,decision=decision,)
