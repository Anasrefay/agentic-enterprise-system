"""Compare fixed, rule-based and query-only routing on the same dev tasks.

All three methods accept the same :class:`RoutingInput` and return the same
:class:`RoutingOutput` shape, so results can be compared directly. Every
attempt is appended to a JSONL results file with success, model, tokens,
latency and cost.
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from routing.model_adapter import MODEL_CONFIG
from routing.query_only_routing import make_query_only_route_decision
from routing.route_decision import RouteDecision
from routing.route_executor import execute_route
from routing.routing_rules import make_route_decision


TASKS_FILE = PROJECT_ROOT / "experiments" / "dev_tasks.yaml"
RESULTS_FILE = PROJECT_ROOT / "experiments" / "routing_comparison_results.jsonl"
CONFIG_FILE = PROJECT_ROOT / "configs" / "models.yaml"

VALID_METHODS = ("fixed", "rule_based", "query_only")
DIFFICULTY_TO_RISK = {
    "easy": "low",
    "medium": "medium",
    "hard": "high",
}


@dataclass(frozen=True)
class RoutingInput:
    """Unified input: a raw task prompt plus optional metadata."""

    task_id: str
    text: str
    category: str = "business_research"
    difficulty: str = "medium"


@dataclass(frozen=True)
class RoutingOutput:
    """Unified output: one row per (task, routing method)."""

    method: str
    task_id: str
    selected_model: str
    status: str
    requested_model: str | None = None
    resolved_model: str | None = None
    response: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float | None = None
    error: str | None = None
    policy_version: str = ""
    reason: str = ""
    requires_verification: bool = False
    requires_human_approval: bool = False

    def to_record(self, task_input: RoutingInput, timestamp: str) -> dict:
        return {
            "timestamp": timestamp,
            "task_id": task_input.task_id,
            "category": task_input.category,
            "difficulty": task_input.difficulty,
            "method": self.method,
            "selected_model": self.selected_model,
            "requested_model": self.requested_model,
            "resolved_model": self.resolved_model,
            "status": self.status,
            "response": self.response,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
            "cost_usd": self.cost_usd,
            "error": self.error,
            "policy_version": self.policy_version,
            "reason": self.reason,
            "requires_verification": self.requires_verification,
            "requires_human_approval": self.requires_human_approval,
            "evaluation": "pending",
        }


def load_tasks() -> list[dict]:
    with open(TASKS_FILE, "r", encoding="utf-8") as file:
        return yaml.safe_load(file)["tasks"]


def build_input(task: dict) -> RoutingInput:
    return RoutingInput(
        task_id=task["id"],
        text=task["prompt"].strip(),
        category=task.get("category", "business_research"),
        difficulty=task.get("difficulty", "medium"),
    )


def select_decision(
    method: str,
    task_input: RoutingInput,
    fixed_model: str,
) -> RouteDecision:
    """Map a unified input to a routing decision using the chosen method."""
    if method not in VALID_METHODS:
        raise ValueError(
            f"Unknown routing method: {method}. "
            f"Available methods: {', '.join(VALID_METHODS)}"
        )

    if method == "fixed":
        if fixed_model not in MODEL_CONFIG["models"]:
            raise ValueError(
                f"Unknown fixed model alias: {fixed_model}. "
                f"Available models: {list(MODEL_CONFIG['models'])}"
            )

        base = make_route_decision(
            task_id=task_input.task_id,
            task_category="business_research",
            risk_level="low",
        )
        return replace(
            base,
            selected_model=fixed_model,
            reason=f"Fixed routing always uses the '{fixed_model}' model.",
            policy_version="fixed-1.0",
        )

    if method == "rule_based":
        risk = DIFFICULTY_TO_RISK.get(task_input.difficulty, "medium")
        return make_route_decision(
            task_id=task_input.task_id,
            task_category=task_input.category,
            risk_level=risk,
        )

    return make_query_only_route_decision(
        task_id=task_input.task_id,
        text=task_input.text,
    )


def requested_model_for(decision: RouteDecision) -> str | None:
    alias = decision.selected_model

    if alias not in MODEL_CONFIG["models"]:
        return None

    return MODEL_CONFIG["models"][alias]["model"]


def run_one(
    task_input: RoutingInput,
    method: str,
    fixed_model: str,
) -> RoutingOutput:
    """Execute one task with one routing method."""
    decision = select_decision(method, task_input, fixed_model)
    common = {
        "method": method,
        "task_id": task_input.task_id,
        "selected_model": decision.selected_model or "",
        "requested_model": requested_model_for(decision),
        "policy_version": decision.policy_version,
        "reason": decision.reason,
        "requires_verification": decision.requires_verification,
        "requires_human_approval": decision.requires_human_approval,
    }

    try:
        response = execute_route(decision, task_input.text, "primary")
    except Exception as error:
        return RoutingOutput(
            **common,
            status="failed",
            error=str(error),
        )

    return RoutingOutput(
        **common,
        status="success",
        resolved_model=response.resolved_model,
        response=response.content,
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
        total_tokens=response.total_tokens,
        latency_ms=response.latency_ms,
        cost_usd=response.cost_usd,
    )


def append_record(record: dict, results_path: Path) -> None:
    results_path.parent.mkdir(parents=True, exist_ok=True)
    with open(results_path, "a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_routing_benchmark(
    tasks: list[dict],
    methods: tuple[str, ...] = VALID_METHODS,
    fixed_model: str = "low",
    results_path: Path | str = RESULTS_FILE,
    delay: float = 0.0,
    sleep_fn=time.sleep,
) -> list[dict]:
    """Run every task through every method and return the written records."""
    results_path = Path(results_path)
    records: list[dict] = []

    for method in methods:
        for task in tasks:
            task_input = build_input(task)
            output = run_one(task_input, method, fixed_model)
            record = output.to_record(
                task_input,
                datetime.now(timezone.utc).isoformat(),
            )
            append_record(record, results_path)
            records.append(record)

            print(
                f"{task_input.task_id} | {method} -> "
                f"{output.selected_model} | {output.status}"
            )

            if delay > 0:
                sleep_fn(delay)

    return records


def summarize(records: list[dict]) -> None:
    print("\nMethod summary")
    print("-" * 72)

    for method in VALID_METHODS:
        subset = [record for record in records if record["method"] == method]
        if not subset:
            continue

        successes = [record for record in subset if record["status"] == "success"]
        avg_latency = (
            round(
                sum(record["latency_ms"] for record in successes)
                / len(successes),
                2,
            )
            if successes else 0.0
        )

        print(
            f"{method:11s} | success {len(successes)}/{len(subset)} "
            f"| tokens {sum(r['total_tokens'] for r in successes)} "
            f"| avg latency {avg_latency} ms "
            f"| cost {sum(r['cost_usd'] or 0 for r in successes):.4f}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run dev tasks through fixed, rule-based and query-only routing. "
            "Rule-based maps easy/medium/hard difficulty to low/medium/high risk."
        )
    )
    parser.add_argument(
        "--methods",
        default=",".join(VALID_METHODS),
        help="Comma-separated methods: fixed,rule_based,query_only.",
    )
    parser.add_argument(
        "--fixed-model",
        default="low",
        help="Model alias used by the fixed method.",
    )
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--delay", type=float, default=3.0)
    parser.add_argument(
        "--results",
        default=str(RESULTS_FILE),
        help="JSONL file that receives one row per (task, method).",
    )

    args = parser.parse_args()

    methods = tuple(
        method.strip()
        for method in args.methods.split(",")
        if method.strip()
    )
    invalid = [method for method in methods if method not in VALID_METHODS]
    if invalid:
        raise ValueError(f"Unknown routing methods: {invalid}")

    if args.start < 0 or args.limit < 1:
        raise ValueError("start must be >= 0 and limit must be >= 1.")

    tasks = load_tasks()[args.start:args.start + args.limit]

    records = run_routing_benchmark(
        tasks=tasks,
        methods=methods,
        fixed_model=args.fixed_model,
        results_path=Path(args.results),
        delay=args.delay,
    )

    summarize(records)
    print("\nResults saved to:", args.results)


if __name__ == "__main__":
    main()
