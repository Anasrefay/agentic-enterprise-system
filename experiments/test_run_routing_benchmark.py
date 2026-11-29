
import json
from types import SimpleNamespace

import pytest

from experiments import run_routing_benchmark as benchmark


def make_response(decision):
    return SimpleNamespace(
        content=f"answer for {decision.selected_model}",
        requested_model=benchmark.MODEL_CONFIG["models"][decision.selected_model]["model"],
        resolved_model=decision.selected_model,
        input_tokens=10,
        output_tokens=20,
        total_tokens=30,
        latency_ms=12.5,
        cost_usd=0.0,
    )


def make_tasks():
    return [
        {
            "id": "T01",
            "category": "business_research",
            "difficulty": "easy",
            "prompt": "What are the opening hours?",
        },
        {
            "id": "T02",
            "category": "analysis",
            "difficulty": "hard",
            "prompt": "Calculate the profit margin and show the formula.",
        },
    ]


def test_benchmark_runs_same_tasks_through_all_methods(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "execute_route", lambda decision, prompt, role: make_response(decision))
    results_path = tmp_path / "routing_results.jsonl"

    records = benchmark.run_routing_benchmark(
        tasks=make_tasks(),
        methods=benchmark.VALID_METHODS,
        fixed_model="low",
        results_path=results_path,
        delay=0,
        sleep_fn=lambda _: None,
    )

    assert len(records) == 6

    by_task_and_method = {
        (record["task_id"], record["method"]): record
        for record in records
    }

    for task_id in ("T01", "T02"):
        assert {
            record["method"]
            for record in records
            if record["task_id"] == task_id
        } == set(benchmark.VALID_METHODS)

    assert by_task_and_method[("T01", "fixed")]["selected_model"] == "low"
    assert by_task_and_method[("T01", "rule_based")]["selected_model"] == "low"
    assert by_task_and_method[("T01", "query_only")]["selected_model"] == "low"

    assert by_task_and_method[("T02", "fixed")]["selected_model"] == "low"
    assert by_task_and_method[("T02", "rule_based")]["selected_model"] == "high"
    assert by_task_and_method[("T02", "query_only")]["selected_model"] == "medium"

    for record in records:
        assert record["status"] == "success"
        assert record["total_tokens"] == 30
        assert record["latency_ms"] == 12.5
        assert record["cost_usd"] == 0.0
        assert record["requested_model"]
        assert record["policy_version"]
        assert record["reason"]
        assert record["response"].startswith("answer for ")

    written = [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert written == records


def test_benchmark_logs_failed_calls_with_unified_fields(tmp_path, monkeypatch):
    def fail(decision, prompt, role):
        raise RuntimeError("provider down")

    monkeypatch.setattr(benchmark, "execute_route", fail)
    results_path = tmp_path / "failed_results.jsonl"

    records = benchmark.run_routing_benchmark(
        tasks=make_tasks()[:1],
        methods=("query_only",),
        results_path=results_path,
        delay=0,
        sleep_fn=lambda _: None,
    )

    assert len(records) == 1
    record = records[0]
    assert record["status"] == "failed"
    assert record["error"] == "provider down"
    assert record["selected_model"] == "low"
    assert record["requested_model"] == benchmark.MODEL_CONFIG["models"]["low"]["model"]
    assert record["total_tokens"] == 0
    assert record["response"] is None


def test_unknown_method_is_rejected():
    task_input = benchmark.RoutingInput(
        task_id="T01",
        text="What are the opening hours?",
    )

    with pytest.raises(ValueError, match="Unknown routing method"):
        benchmark.select_decision("unknown", task_input, "low")


def test_unknown_fixed_model_is_rejected():
    task_input = benchmark.RoutingInput(
        task_id="T01",
        text="What are the opening hours?",
    )

    with pytest.raises(ValueError, match="Unknown fixed model alias"):
        benchmark.select_decision("fixed", task_input, "unknown")
