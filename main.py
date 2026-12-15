"""Single entry point for the whole system.

    python main.py "Please refund order ORD-1001"       # one request, interactive
    python main.py --demo                                # the end-to-end refund demo
    python main.py --evaluate                            # M6: run all test scenarios
    python main.py --evaluate --router fixed:large       # M6: compare with a baseline

Options: --tenant T1  --actor agent-T1  --yes (auto-approve as manager-T1)
No API key -> offline mode (LiteLLM mock responses). Set OPENROUTER_API_KEY for real models.
"""

import argparse
import json

from common.contracts import Request
from m1_orchestration.graph import run_request
from m2_routing.llm import llm_mode
from m2_routing.router import Router
from m4_business.database import new_sandbox
from m6_evaluation.evaluate import print_trace, run_evaluation

DEMO_REQUEST = "Customer Mona says her order arrived recently and wants her money back. Please refund it."


def ask_human(auto_yes: bool, scripted: list | None = None):
    """Answer interrupts from the terminal (or from a script for the demo)."""
    def answer(payload: dict):
        if payload["type"] == "clarification":
            print(f"\n[CLARIFICATION] {payload['question']}")
            fields = payload["missing_fields"]
            if scripted:
                reply = scripted.pop(0)
                print(f"  > {reply}")
            else:
                reply = input("  > ").strip()
            return {fields[0]: reply} if len(fields) == 1 else json.loads(reply)
        print(f"\n[APPROVAL NEEDED] {payload['action']}  hash={payload['action_hash'][:12]}...")
        print(json.dumps(payload["details"], indent=2))
        ok = auto_yes or input("  Approve as manager-T1? [y/N] ").strip().lower() == "y"
        print(f"  > {'approved' if ok else 'refused'} by manager-T1")
        return {"approved": ok, "approver_id": "manager-T1"}
    return answer


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent business system")
    parser.add_argument("text", nargs="?", help="the request to run")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--router", default="adaptive", help="adaptive | fixed:small|medium|large")
    parser.add_argument("--tenant", default="T1")
    parser.add_argument("--actor", default="agent-T1")
    parser.add_argument("--yes", action="store_true", help="auto-approve")
    args = parser.parse_args()
    print(f"LLM mode: {llm_mode()}")

    if args.evaluate:
        run_evaluation(Router(args.router))
        return
    text = DEMO_REQUEST if args.demo or not args.text else args.text
    scripted = ["ORD-1001"] if args.demo or not args.text else None
    print(f"Request: {text}")
    state = run_request(Request(text=text, tenant_id=args.tenant, actor_id=args.actor),
                        new_sandbox(), Router(args.router),
                        ask_human(args.yes or args.demo, scripted))
    print_trace(state)


if __name__ == "__main__":
    main()
