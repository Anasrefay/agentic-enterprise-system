import json
import time
from types import SimpleNamespace

from routing.supervision.io import load_case_catalog, load_candidate_configs, read_jsonl
from routing.supervision.runner import run_candidate_configs, run_one


def make_case(case_id="T02"):
    return next(
        case for case in load_case_catalog(case_ids=[case_id])
        if case.case_id == case_id
    )


def configs():
    return {config.config_id: config for config in load_candidate_configs()}


def make_response(**overrides):
    data = {
        "content": "answer",
        "requested_model": "provider/model",
        "resolved_model": "model",
        "input_tokens": 10,
        "output_tokens": 20,
        "total_tokens": 30,
        "latency_ms": 12.5,
        "cost_usd": 0.0,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_run_one_records_success_and_failure_durations():
    case = make_case()
    config = configs()["low"]

    success = run_one(
        case, config,
        execute_fn=lambda decision, text, role: make_response(),
        batch_id="b1",
    )
    failure = run_one(
        case, config,
        execute_fn=lambda decision, text, role: (_ for _ in ()).throw(
            RuntimeError("provider down")
        ),
        batch_id="b1",
    )

    assert success.status == "success"
    assert success.duration_ms is not None and success.duration_ms >= 0
    assert success.response == "answer"
    assert failure.status == "failed"
    assert failure.duration_ms is not None and failure.duration_ms >= 0
    assert failure.error_type == "RuntimeError"
    assert failure.error == "provider down"
    assert failure.cost_usd is None


def test_timeout_is_recorded_as_a_failure_with_duration():
    case = make_case()
    config = configs()["low"]

    def slow_executor(decision, text, role):
        time.sleep(0.2)
        return make_response()

    observation = run_one(
        case,
        config,
        execute_fn=slow_executor,
        timeout_s=0.01,
    )

    assert observation.status == "failed"
    assert observation.error_type == "TimeoutError"
    assert observation.duration_ms is not None
    assert observation.duration_ms >= 0


def test_run_candidate_configs_writes_every_attempt(tmp_path):
    path = tmp_path / "raw.jsonl"
    cases = [make_case("T02"), make_case("T03")]
    cfg = [configs()["low"], configs()["medium"]]

    def execute(decision, text, role):
        if decision.selected_model == "medium":
            raise RuntimeError("rate limited")
        return make_response()

    result = run_candidate_configs(
        cases,
        cfg,
        output_path=path,
        batch_id="batch-1",
        execute_fn=execute,
        delay=0,
        resume=False,
        progress=lambda _: None,
    )

    assert result["attempted"] == 4
    assert result["succeeded"] == 2
    assert result["failed"] == 2
    written = read_jsonl(path)
    assert len(written) == 4
    assert {row["config_id"] for row in written} == {"low", "medium"}
    assert all(row["duration_ms"] is not None for row in written)
    assert all(row["run_batch_id"] == "batch-1" for row in written)
    assert all(row["source"].endswith("raw.jsonl") for row in written)


def test_resume_skips_successes_and_retries_failures(tmp_path):
    path = tmp_path / "raw.jsonl"
    cases = [make_case("T02")]
    cfg = [configs()["low"], configs()["medium"]]

    def only_low_works(decision, text, role):
        if decision.selected_model == "high" or decision.selected_model == "medium":
            # Infrastructure failure: retried on resume, never a completed eval.
            raise RuntimeError("litellm.RateLimitError: 429 rate limit exceeded")
        return make_response()

    first = run_candidate_configs(
        cases, cfg,
        output_path=path,
        execute_fn=only_low_works,
        delay=0,
        resume=False,
        progress=lambda _: None,
    )
    assert first["succeeded"] == 1
    assert first["failed"] == 1

    retried = run_candidate_configs(
        cases, cfg,
        output_path=path,
        execute_fn=lambda decision, text, role: make_response(),
        delay=0,
        resume=True,
        progress=lambda _: None,
    )

    assert retried["attempted"] == 1
    assert retried["skipped"] == 1
    assert retried["succeeded"] == 1
    rows = read_jsonl(path)
    assert len(rows) == 3
    latest = {}
    for row in rows:
        latest[row["config_id"]] = row
    assert latest["low"]["status"] == "success"
    assert latest["medium"]["status"] == "success"
