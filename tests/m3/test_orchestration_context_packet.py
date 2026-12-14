from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.request import Request
from orchestration.contracts.step_result import Fact, StepResult
from orchestration.contracts.task_state import TaskState
from orchestration.integrations.context_packets import build_node_context_packet


def test_context_packet_contains_only_direct_dependency_facts_for_request_tenant():
    state = TaskState.new(Request(goal="prepare refund", context={"tenant_id": "T1"}))
    state.results["collect_order"] = StepResult.ok(
        "collect_order",
        facts=(Fact(key="order.status", claim="status=delivered", source="orders:ORD-1005", confidence=1.0, authoritative=True),),
    )
    state.results["unrelated"] = StepResult.ok(
        "unrelated",
        facts=(Fact(key="customer.name", claim="name=Example", source="customers:C-9", confidence=1.0, authoritative=True),),
    )
    node = PlanNode(
        node_id="refund_model", role="Finance", instruction="Review refund",
        depends_on=("collect_order",), output_schema={"type": "object"},
        side_effect_class="none",
    )
    packet = build_node_context_packet(node, state)
    assert packet.tenant_id == "T1"
    assert packet.role.value == "finance"
    assert len(packet.facts) == 1
    assert packet.facts[0].source_ref == "orders:ORD-1005"
    assert packet.dependency_refs == ("orders:ORD-1005",)
