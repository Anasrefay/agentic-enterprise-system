import json

from orchestration.contracts.plan import Plan
from orchestration.scheduler.dag import DAG
from orchestration.workflow import CASES, WorkflowOrchestrator, get_case, list_cases
from orchestration.workflow.cases import CaseSpec
from orchestration.workflow.graph import route_pattern
from orchestration.workflow.planner import StructuredPlanner


def test_case_catalog_has_20_cases_covering_all_patterns():
    cases = list_cases()
    assert len(cases) == 20
    assert {c.pattern for c in cases} == {
        "single_agent",
        "sequential_specialist",
        "parallel_read",
    }
    # every case must declare an explicit expected terminal outcome
    assert {c.expected_status for c in cases} == {"completed", "blocked", "failed"}


def test_rule_based_routing_selects_expected_patterns():
    assert route_pattern("lookup order", {"task": "order_lookup"}) == "single_agent"
    assert route_pattern("assess refund", {"workflow": "refund_assessment"}) == "sequential_specialist"
    assert route_pattern("snapshot", {"workflow": "order_policy_snapshot"}) == "parallel_read"
    # explicit pattern wins
    assert route_pattern("anything", {"pattern": "parallel_read"}) == "parallel_read"


def test_structured_planner_produces_typed_plans_for_three_patterns():
    planner = StructuredPlanner()

    single = planner.build("single_agent", goal="g", context={"task": "order_lookup", "order_id": "ORD-1001"})
    seq = planner.build(
        "sequential_specialist",
        goal="g",
        context={"workflow": "refund_assessment", "order_id": "ORD-1001"},
    )
    par = planner.build(
        "parallel_read",
        goal="g",
        context={"workflow": "order_policy_snapshot", "order_id": "ORD-1001", "topic": "refund"},
    )

    assert isinstance(single, Plan)
    assert isinstance(seq, Plan)
    assert isinstance(par, Plan)

    assert [n.node_id for n in single.nodes] == ["single_agent"]
    assert [n.node_id for n in seq.nodes] == ["collect_order","assess_policy","prepare_refund","compose_decision","commit_refund",]
    assert [n.depends_on for n in seq.nodes] == [(),("collect_order",),("assess_policy",),("prepare_refund",),("compose_decision",),]
    assert [n.node_id for n in par.nodes] == ["read_order", "read_policy", "merge_snapshot"]
    assert par.nodes[0].depends_on == ()
    assert par.nodes[1].depends_on == ()
    assert par.nodes[2].depends_on == ("read_order", "read_policy")

    # parallel reads are in the same ready layer; merge comes after
    layers = DAG(par.nodes).layers()
    assert layers == [["read_order", "read_policy"], ["merge_snapshot"]]


def test_parallel_merge_is_deterministic():
    orch = WorkflowOrchestrator()
    r1 = orch.run_case_id("PR-01").to_dict()
    r2 = orch.run_case_id("PR-01").to_dict()

    # full outputs should be identical across runs
    assert r1["status"] == "completed"
    assert r1["outputs"] == r2["outputs"]
    merge = r1["outputs"]["merge_snapshot"]
    assert merge["sources"] == ["read_order", "read_policy"]
    assert list(merge["merged_inputs"].keys()) == ["read_order", "read_policy"]
    assert merge["snapshot"]["order_id"] == "ORD-1001"
    assert merge["snapshot"]["policy_topic"] == "refund"


def test_all_20_cases_end_with_expected_terminal_status_and_reason():
    orch = WorkflowOrchestrator()
    results = [orch.run_case(case) for case in CASES]

    assert len(results) == 20
    for case, result in zip(CASES, results):
        assert result.status in {"completed", "blocked", "failed"}
        assert isinstance(result.reason, str) and result.reason.strip()
        assert result.status == case.expected_status, (
            f"{case.case_id}: expected {case.expected_status} got {result.status} ({result.reason})"
        )
        if case.expected_reason_contains:
            assert case.expected_reason_contains in result.reason, (
                f"{case.case_id}: expected reason to contain {case.expected_reason_contains!r}, got {result.reason!r}"
            )


def test_cli_json_output_shape():
    # Sanity check the case payload shape used by CLI --json.
    orch = WorkflowOrchestrator()
    payload = orch.run_case(get_case("SA-01")).to_dict()
    assert json.loads(json.dumps(payload))["status"] == "completed"
    assert "case_id" in payload and "reason" in payload and "pattern" in payload

def test_refund_workflow_requires_approval_before_commit():
    orchestrator = WorkflowOrchestrator()

    # Approval denied: refund must not be committed.
    denied = orchestrator.run_case_id("SS-06")

    assert denied.status == "blocked"
    assert denied.node_statuses["prepare_refund"] == "completed"
    assert denied.node_statuses["commit_refund"] == "blocked"
    assert "approval denied" in denied.node_reasons["commit_refund"]
    assert denied.outputs["prepare_refund"]["prepared"] is True
    assert "commit_refund" not in denied.outputs

    # Approval granted: refund should be committed.
    approved = orchestrator.run_case_id("SS-07")

    assert approved.status == "completed"
    assert approved.node_statuses["commit_refund"] == "completed"

    committed = approved.outputs["commit_refund"]

    assert committed["success"] is True
    assert committed["status"] == "committed"
    assert committed["order_status"] == "refunded"
    assert committed["refund_amount"] == "301.00"
    assert committed["order_version"] == 2
    assert committed["refund_id"]
    assert committed["operation_id"]
    assert committed["verification"]["passed"] is True
    assert "refund_amount_matches_prepared" in committed["verification"]["passed_predicates"]
    assert committed["independent_oracle"]["success"] is True
    assert committed["independent_oracle"]["violations"] == []


def test_refund_workflow_rejects_cross_tenant_order_access():
    orchestrator = WorkflowOrchestrator()
    result = orchestrator.run_case(
        CaseSpec(
            case_id="SS-TENANT-MISMATCH",
            pattern="sequential_specialist",
            goal="Attempt refund assessment under the wrong tenant.",
            context={
                "pattern": "sequential_specialist",
                "workflow": "refund_assessment",
                "order_id": "ORD-1005",
                "tenant_id": "T2",
                "approved": True,
            },
            expected_status="blocked",
            expected_reason_contains="tenant mismatch",
            description="Cross-tenant order access must be blocked.",
        )
    )
    assert result.status == "blocked"
    assert "tenant mismatch" in result.node_reasons["collect_order"]
    assert "commit_refund" not in result.outputs
