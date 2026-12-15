"""Whole system: one request flows through M1-M6, and every M6 scenario passes."""
from common.contracts import Request
from m1_orchestration.graph import run_request
from m2_routing.router import Router
from m4_business.database import new_sandbox
from m6_evaluation.cases import CASES
from m6_evaluation.evaluate import run_evaluation


def test_refund_flows_through_all_modules():
    asked = []

    def human(payload):
        asked.append(payload["type"])
        if payload["type"] == "clarification":
            return {"order_id": "ORD-1001"}
        return {"approved": True, "approver_id": "manager-T1"}

    state = run_request(Request(text="The customer wants her money back, please refund."),
                        new_sandbox(), Router(), human)
    assert state["status"] == "completed", state["reason"]
    assert asked == ["clarification", "approval"]
    modules = {e.module for e in state["trace"]}
    assert {"M1", "M2", "M5"} <= modules
    events = [e.event for e in state["trace"]]
    assert events.index("approval_recorded") < events.index("write") < events.index("verified")
    assert "refund-policy:2.0:4" in state["results"]["prepare"].evidence_ids  # M3 evidence
    assert state["ledger"].get("refund.amount") == "1450.00"                  # M3 ledger
    assert "1450.00" in state["answer"]                                       # M4 + M2 output


def test_all_evaluation_scenarios_pass():
    rows = run_evaluation(Router(), CASES, write_files=False)
    failed = {r["case"]: r["problems"] for r in rows if not r["passed"]}
    assert not failed
    assert sum(r["duplicate_writes"] for r in rows) == 0
    assert sum(r["unauthorized_writes"] for r in rows) == 0
