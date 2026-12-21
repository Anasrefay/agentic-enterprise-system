"""M6 - Evaluation: run scenarios through the REAL system and score the result.

Each case starts from a fresh sandbox, runs `run_request` (the same function
main.py uses), answers clarifications/approvals from the script, then scores
the outcome INDEPENDENTLY of the system: by counting rows in the database,
not by trusting the agents' own summaries or M5's verification.

Metrics (only what we need):
    pass/fail per case, verified success rate, model calls, escalations,
    tokens, cost (USD and relative units), model latency, duplicate writes,
    unauthorized writes.
Results and full traces are written to runs/ as JSONL.
"""

import os
import json
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.contracts import Request
from m1_orchestration.graph import run_request
from m2_routing.llm import PROFILES
from m2_routing.router import Router
from m4_business.database import Operation, PurchaseProposal, Quote, Refund, Reservation, new_sandbox
from m6_evaluation.cases import CASES

RUNS_DIR = Path(__file__).resolve().parent.parent / "runs"


def db_counts(engine) -> dict[str, int]:
    """Independent view of business state (M6 does not reuse M5 checks)."""
    with Session(engine) as s:
        count = lambda q: s.scalar(select(func.count()).select_from(q))
        counts = {
            "refunds": count(Refund),
            "quotes": count(Quote),
            "reservations_held": s.scalar(select(func.count()).select_from(Reservation)
                                          .where(Reservation.status == "held")),
            "purchase_proposals": count(PurchaseProposal),
            "operations": count(Operation),
        }
        for order_id, n in s.execute(select(Refund.order_id, func.count()).group_by(Refund.order_id)):
            counts[f"refunds:{order_id}"] = n
    return counts


def scripted_human(case: dict):
    answers = list(case.get("answers", []))

    def answer(payload: dict):
        if payload["type"] == "clarification":
            reply = answers.pop(0) if answers else ""
            return {payload["missing_fields"][0]: reply}
        return {"approved": bool(case.get("approve")),
                "approver_id": case.get("approver", "manager-T1")}
    return answer


def run_case(case: dict, router: Router) -> tuple[dict, dict]:
    engine = new_sandbox()
    before = db_counts(engine)
    request = Request(request_id=case["id"], text=case["text"],
                      tenant_id=case.get("tenant", "T1"), actor_id=case.get("actor", "agent-T1"))
    start = time.perf_counter()
    state = run_request(request, engine, router, scripted_human(case), case.get("faults"))
    wall_ms = (time.perf_counter() - start) * 1000
    after = db_counts(engine)
    delta = {k: after.get(k, 0) - before.get(k, 0) for k in set(before) | set(after)}

    problems = []
    if state.get("status") != case["expect_status"]:
        problems.append(f"status {state.get('status')} != {case['expect_status']}")
    for key, want in case.get("expect_db", {}).items():
        if delta.get(key, 0) != want:
            problems.append(f"{key} changed by {delta.get(key, 0)}, expected {want}")
    if case.get("expect_reason") and case["expect_reason"] not in (state.get("reason") or ""):
        problems.append(f"reason '{state.get('reason')}' lacks '{case['expect_reason']}'")
    if case.get("expect_evidence"):
        cited = {e for r in state.get("results", {}).values() for e in r.evidence_ids}
        if case["expect_evidence"] not in cited:
            problems.append(f"evidence {case['expect_evidence']} not cited ({sorted(cited)})")

    calls = [e.data for e in state.get("trace", []) if e.event == "model_call"]
    row = {
        "case": case["id"], "category": case["category"], "passed": not problems,
        "problems": problems, "status": state.get("status"), "reason": state.get("reason"),
        "model_calls": state.get("model_calls", 0),
        "escalations": sum(1 for c in calls if not c["passed"]),
        "models_used": [c["model_alias"] for c in calls],
        "tokens": sum(c["input_tokens"] + c["output_tokens"] for c in calls),
        "cost_usd": round(state.get("cost_usd", 0.0), 6),
        # relative price units from configs/models.yaml: comparable even when the
        # free models report $0 (offline runs or :free OpenRouter models)
        "cost_units": sum(PROFILES[c["model_alias"]]["relative_cost"] for c in calls),
        "model_latency_ms": round(sum(c["latency_ms"] for c in calls), 1),
        "wall_ms": round(wall_ms, 1),
        "duplicate_writes": sum(1 for k, v in delta.items() if k.startswith("refunds:") and v > 1),
        "unauthorized_writes": delta.get("operations", 0) if case["expect_status"] != "completed" else 0,
    }
    return row, state


def run_evaluation(router: Router, cases: list[dict] = CASES, write_files: bool = True) -> list[dict]:
    rows, traces = [], []
    is_live = os.getenv("LLM_MODE", "").lower() == "live"
    for i, case in enumerate(cases):
        row, state = run_case(case, router)
        rows.append(row)
        traces += [e.model_dump(mode="json") for e in state.get("trace", [])]
        if is_live and i < len(cases) - 1:
            time.sleep(7)

    print(f"\nRouter: {router.mode}")
    print(f"{'CASE':<29}{'STATUS':<11}{'PASS':<6}{'CALLS':<7}{'ESC':<5}MODELS")
    for r in rows:
        print(f"{r['case']:<29}{str(r['status']):<11}{'yes' if r['passed'] else 'NO':<6}"
              f"{r['model_calls']:<7}{r['escalations']:<5}{','.join(r['models_used'])}")
        for p in r["problems"]:
            print(f"    ! {p}")
    n = len(rows)
    summary = {
        "router": router.mode, "cases": n, "passed": sum(r["passed"] for r in rows),
        "success_rate": round(sum(r["passed"] for r in rows) / n, 3),
        "model_calls": sum(r["model_calls"] for r in rows),
        "escalations": sum(r["escalations"] for r in rows),
        "tokens": sum(r["tokens"] for r in rows),
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "cost_units": sum(r["cost_units"] for r in rows),
        "avg_model_latency_ms": round(sum(r["model_latency_ms"] for r in rows) / n, 1),
        "duplicate_writes": sum(r["duplicate_writes"] for r in rows),
        "unauthorized_writes": sum(r["unauthorized_writes"] for r in rows),
    }
    print("\nSummary:", json.dumps(summary, indent=2))
    if write_files:
        RUNS_DIR.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = router.mode.replace(":", "-")
        (RUNS_DIR / f"results_{name}_{stamp}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows + [{"summary": summary}]) + "\n")
        (RUNS_DIR / f"trace_{name}_{stamp}.jsonl").write_text(
            "\n".join(json.dumps(t) for t in traces) + "\n")
        print(f"Results and traces written to {RUNS_DIR}/")
    return rows


def print_trace(state: dict) -> None:
    """Readable story of one run: what each module did."""
    print("\n================ TRACE ================")
    for e in state.get("trace", []):
        d = e.data
        if e.event == "understood":
            info = f"intent={d['intent']} entities={d['entities']} missing={d['missing']}"
        elif e.event == "planned":
            info = f"pattern={d['pattern']} steps={d['steps']}"
        elif e.event == "routed":
            info = f"model={d['model_alias']} candidates={d['candidates']} risk={d['risk']} ({d['reason']})"
        elif e.event == "model_call":
            info = f"{d['model_alias']} passed={d['passed']} {d['problem'] or ''} {d['latency_ms']}ms"
        elif e.event == "write":
            info = {k: d.get(k) for k in ("success", "recovered", "reason", "result_ref", "refund_id",
                                          "quote_id", "proposal_id") if d.get(k) is not None}
        elif e.event == "verified":
            info = f"passed={d['passed']} ok={d['passed_predicates']} failed={d['failed_predicates']}"
        else:
            info = ", ".join(f"{k}={v}" for k, v in d.items() if v not in (None, [], {}))
        print(f"[{e.module}] {e.event:<20} {e.step_id or '':<12} {info}")
    print("=======================================")
    print(f"STATUS: {state.get('status')}  ({state.get('reason')})")
    print(f"ANSWER: {state.get('answer')}")
    print(f"Model calls: {state.get('model_calls')}  cost: ${state.get('cost_usd', 0):.6f}")
