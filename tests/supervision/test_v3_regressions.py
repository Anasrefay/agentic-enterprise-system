"""Offline tests for key rotation, costing, infra separation, multi-step."""

import threading
from types import SimpleNamespace

import pytest

import routing.model_adapter as adapter
from routing.model_adapter import ProviderKeyPool, ProviderUnavailableError
from routing.supervision.costing import aggregate_costs, summarize_records
from routing.supervision.failures import classify_observation
from routing.supervision.io import load_case_catalog, load_candidate_configs, read_jsonl
from routing.supervision.labels import build_labels
from routing.supervision.pipeline import build_dataset
from routing.supervision.runner import run_candidate_configs, run_one_with_steps
from routing.supervision.types import RunObservation
from routing.pricing import estimate_cost


# --------------------------------------------------------------------------
# API key rotation
# --------------------------------------------------------------------------

class FakeHttpError(Exception):
    def __init__(self, message, status_code, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


def fake_response(content="ok", cost=0.0):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=10, completion_tokens=5, total_tokens=15,
            prompt_tokens_details=SimpleNamespace(cached_tokens=2),
        ),
        model="openrouter/liquid/lfm-3-1.7b:free",
        _hidden_params={"response_cost": cost},
    )


def make_pool(keys=("k1-secret", "k2-secret", "k3-secret"), clock=None):
    return ProviderKeyPool(
        {"openrouter": list(keys), "groq": ["groq-secret"]},
        clock=clock or (lambda: 1000.0),
    )


def test_rate_limit_retries_same_key_after_retry_after(monkeypatch):
    seen_keys = []
    sleeps = []
    calls = {"n": 0}

    def fake_completion(model, messages, api_key=None, **kw):
        seen_keys.append(api_key)
        calls["n"] += 1
        if calls["n"] == 1:
            raise FakeHttpError(
                f"429 rate limit exceeded using key {api_key}", 429,
                {"Retry-After": "30"},
            )
        return fake_response()

    monkeypatch.setattr(adapter, "completion", fake_completion)
    pool = make_pool()
    response = adapter.call_model(
        "low", "hi", key_pool=pool, sleep_fn=sleeps.append,
        jitter_fn=lambda a, b: 0.0,
    )

    # Phase A policy: bounded same-key retry respecting Retry-After first.
    assert seen_keys == ["k1-secret", "k1-secret"]
    assert sleeps == [30.0]
    assert response.retry_count == 1
    assert response.key_label == "openrouter#1"
    assert response.cached_tokens == 2
    assert response.cost_status == "measured"
    assert "k1-secret" not in repr(pool)
    assert "k2-secret" not in repr(pool)


def test_rate_limited_key_is_cooled_down_and_skipped():
    now = [1000.0]
    pool = make_pool(clock=lambda: now[0])
    lease = pool.acquire("openrouter")
    pool.report_rate_limited(lease, 30.0)
    assert pool.acquire("openrouter").key == "k2-secret"
    now[0] += 31.0
    # After cooldown expiry the cooled key is eligible again.
    assert {pool.acquire("openrouter").key for _ in range(3)} == {
        "k1-secret", "k2-secret", "k3-secret"}


def test_invalid_key_rotates_and_never_leaks(monkeypatch):
    seen = []

    def fake_completion(model, messages, api_key=None, **kw):
        seen.append(api_key)
        if len(seen) == 1:
            raise FakeHttpError(f"401 Invalid API key: {api_key}", 401)
        return fake_response()

    monkeypatch.setattr(adapter, "completion", fake_completion)
    response = adapter.call_model(
        "low", "hi", key_pool=make_pool(), sleep_fn=lambda s: None,
        jitter_fn=lambda a, b: 0.0,
    )
    assert seen == ["k1-secret", "k2-secret"]
    assert response.provider == "openrouter"


def test_invalid_request_is_not_retried(monkeypatch):
    calls = {"n": 0}

    def fake_completion(model, messages, api_key=None, **kw):
        calls["n"] += 1
        raise FakeHttpError("400 invalid request: bad prompt k1-secret", 400)

    monkeypatch.setattr(adapter, "completion", fake_completion)
    with pytest.raises(RuntimeError) as excinfo:
        adapter.call_model(
            "low", "hi", key_pool=make_pool(), sleep_fn=lambda s: None,
            jitter_fn=lambda a, b: 0.0,
        )
    assert calls["n"] == 1
    assert "k1-secret" not in str(excinfo.value)


def test_all_keys_exhausted_raises_infrastructure_error(monkeypatch):
    def fake_completion(model, messages, api_key=None, **kw):
        raise FakeHttpError(f"429 rate limited {api_key}", 429, {"Retry-After": "60"})

    monkeypatch.setattr(adapter, "completion", fake_completion)
    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.call_model(
            "low", "hi", key_pool=make_pool(),
            sleep_fn=lambda s: None, jitter_fn=lambda a, b: 0.0,
        )
    assert excinfo.value.failure_category == "rate_limit"
    assert excinfo.value.provider == "openrouter"
    for secret in ("k1-secret", "k2-secret", "k3-secret", "groq-secret"):
        assert secret not in str(excinfo.value)


def test_provider_pools_are_isolated_and_thread_safe():
    pool = make_pool()
    for _ in range(3):
        lease = pool.acquire("openrouter")
        pool.report_invalid(lease)
    with pytest.raises(ProviderUnavailableError):
        pool.acquire("openrouter")
    # Groq pool untouched by OpenRouter exhaustion.
    assert pool.acquire("groq").key == "groq-secret"

    pool2 = make_pool(clock=lambda: 0.0)
    errors = []

    def worker():
        try:
            for _ in range(50):
                lease = pool2.acquire("openrouter")
                pool2.report_success(lease)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_rate_limit_rotates_after_bounded_same_key_retries(monkeypatch):
    seen = []
    sleeps = []

    def fake_completion(model, messages, api_key=None, **kw):
        seen.append(api_key)
        raise FakeHttpError("429 rate limit", 429, {"Retry-After": "1"})

    monkeypatch.setattr(adapter, "completion", fake_completion)
    pool = ProviderKeyPool(
        {"openrouter": ["k1-secret", "k2-secret"]}, clock=lambda: 1000.0)
    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.call_model(
            "low", "hi", key_pool=pool, sleep_fn=sleeps.append,
            jitter_fn=lambda a, b: 0.0,
        )
    # 1 initial + 2 same-key retries per key, then rotate; all parked ->
    # bounded cooldown wait is attempted once, then exhaustion with metadata.
    assert seen == ["k1-secret"] * 3 + ["k2-secret"] * 3
    assert excinfo.value.failure_category == "rate_limit"
    assert excinfo.value.retry_count == 5


def test_quota_exhaustion_parks_key_and_rotates_immediately(monkeypatch):
    seen = []

    def fake_completion(model, messages, api_key=None, **kw):
        seen.append(api_key)
        if len(seen) == 1:
            raise FakeHttpError("insufficient_quota: billing limit", 402)
        return fake_response()

    monkeypatch.setattr(adapter, "completion", fake_completion)
    pool = make_pool()
    response = adapter.call_model(
        "low", "hi", key_pool=pool, sleep_fn=lambda s: None,
        jitter_fn=lambda a, b: 0.0,
    )
    assert seen == ["k1-secret", "k2-secret"]  # no same-key retry for quota
    assert response.key_label == "openrouter#2"
    # Quota-parked key stays unavailable (long minimum cooldown).
    assert pool.acquire("openrouter").key != "k1-secret"


def test_all_keys_cooling_waits_bounded_and_preserves_retry_count(monkeypatch):
    now = [1000.0]
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        now[0] += s

    pool = ProviderKeyPool(
        {"openrouter": ["k1-secret", "k2-secret"]}, clock=lambda: now[0])
    for _ in range(2):
        pool.report_rate_limited(pool.acquire("openrouter"), 20.0)

    def fake_completion(model, messages, api_key=None, **kw):
        return fake_response()

    monkeypatch.setattr(adapter, "completion", fake_completion)
    response = adapter.call_model(
        "low", "hi", key_pool=pool, sleep_fn=fake_sleep,
        jitter_fn=lambda a, b: 0.0,
    )
    assert sleeps and sleeps[0] == pytest.approx(20.0)
    assert response.retry_count == 0

    # Exhaustion beyond the bounded wait preserves retry metadata.
    pool2 = ProviderKeyPool(
        {"openrouter": ["only-secret"]}, clock=lambda: 1000.0)

    def always_429(model, messages, api_key=None, **kw):
        raise FakeHttpError("429 rate limit", 429, {"Retry-After": "100"})

    monkeypatch.setattr(adapter, "completion", always_429)
    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.call_model(
            "low", "hi", key_pool=pool2, sleep_fn=lambda s: None,
            jitter_fn=lambda a, b: 0.0,
        )
    assert excinfo.value.retry_count == 2  # initial + 2 same-key retries
    assert excinfo.value.failure_category == "rate_limit"
    assert excinfo.value.http_status == 429


def test_discover_key_counts_without_values():
    env = {"OPENROUTER_API_KEY": "x", "OPENROUTER_API_KEY_2": "y",
           "GROQ_API_KEY_1": "z"}
    assert adapter.discover_key_counts(env) == {
        "openrouter": 2, "groq": 1, "gemini": 0}


# --------------------------------------------------------------------------
# Costing
# --------------------------------------------------------------------------

def test_pricing_fallback_and_unavailable():
    cost, source = estimate_cost(
        "openrouter/liquid/lfm-3-1.7b:free", 1000, 500)
    assert cost == 0.0
    assert "pricing-2026-12-13" in source

    cost, status = estimate_cost("unknown/model", 1000, 500)
    assert cost is None and status == "unavailable"


def test_cost_aggregation_never_double_counts():
    runs = [
        {"config_id": "low", "provider": "openrouter",
         "resolved_model": "m1", "scenario_type": "multi_step",
         "cost_usd": 0.30, "cost_status": "measured"},
        {"config_id": "low", "provider": "openrouter",
         "resolved_model": "m1", "scenario_type": "single_shot",
         "cost_usd": None, "cost_status": "unavailable"},
    ]
    steps = [
        {"config_id": "low", "cost_usd": 0.10, "cost_status": "measured",
         "run_complete": True},
        {"config_id": "low", "cost_usd": 0.20, "cost_status": "measured",
         "run_complete": True},
    ]
    report = aggregate_costs(runs, steps)
    # Run total is authoritative: steps already summed into the run record.
    assert report["runs"]["total_known_cost_usd"] == 0.30
    assert report["runs"]["unavailable"] == 1
    assert report["steps_complete_runs_only"]["total_known_cost_usd"] == 0.30
    with pytest.raises(ValueError):
        aggregate_costs(runs, steps, include_steps_in_run_totals=True)


def test_missing_cost_is_not_zero():
    summary = summarize_records([{"cost_usd": None, "cost_status": "unavailable"}])
    assert summary["unavailable"] == 1
    assert summary["total_known_cost_usd"] == 0.0
    assert summary["average_known_cost_usd"] is None


# --------------------------------------------------------------------------
# Infrastructure vs execution separation
# --------------------------------------------------------------------------

def make_obs(**overrides):
    data = dict(
        case_id="T02", config_id="low", status="failed",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=100.0,
        error="litellm.RateLimitError: 429 rate limit exceeded",
        error_type="RuntimeError", evaluation="not_evaluated",
    )
    data.update(overrides)
    return RunObservation(**data)


def test_rate_limit_is_not_a_negative_label():
    obs = make_obs()
    assert classify_observation(obs) == "rate_limit"
    labels = build_labels(obs)
    assert labels["validated_success"] is None
    assert labels["infrastructure_failure"] is True
    assert labels["validation_basis"] == "infrastructure_interrupted"


def test_genuine_failure_stays_negative_label():
    obs = make_obs(error="workflow execution failed: invalid tool arguments")
    labels = build_labels(obs)
    assert labels["validated_success"] is False
    assert labels["infrastructure_failure"] is False


def test_pipeline_excludes_infrastructure_from_rows(tmp_path):
    cases = load_case_catalog(case_ids=["T02", "T03"])
    configs = load_candidate_configs()[:1]
    observations = []
    for case in cases:
        for status, error in (
            ("success", None),
        ):
            observations.append(RunObservation(
                case_id=case.case_id, config_id="low", status=status,
                timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
                cost_usd=0.0, response="answer", error=error,
                evaluation="pass",
            ))
    observations.append(make_obs(case_id="T02"))  # infra, older than success below? newest wins per key
    result = build_dataset(
        cases, configs, observations, dataset_version="infra-v1",
        output_dir=tmp_path, require_complete=False,
        created_at="2026-12-13T00:00:00+00:00", force=True,
    )
    # Infra attempt for T02/low must not erase the completed success.
    assert result.manifest["counts"]["rows"] == 2
    assert result.manifest["counts"]["infrastructure_excluded"] == 0


def test_pipeline_counts_latest_infra_when_no_success(tmp_path):
    cases = load_case_catalog(case_ids=["T02", "T03"])
    configs = load_candidate_configs()[:1]
    ok = RunObservation(
        case_id="T03", config_id="low", status="success",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
        cost_usd=0.0, response="answer", evaluation="pass",
    )
    result = build_dataset(
        cases, configs, [make_obs(case_id="T02"), ok],
        dataset_version="infra-v2", output_dir=tmp_path,
        require_complete=False, created_at="2026-12-13T00:00:00+00:00",
        force=True,
    )
    assert result.manifest["counts"]["rows"] == 1
    assert result.manifest["counts"]["infrastructure_excluded"] == 1
    assert result.manifest["counts"]["infrastructure_by_category"] == {"rate_limit": 1}
    assert result.manifest["coverage"]["missing_pairs"] == [["T02", "low"]]


def test_operational_log_written_on_infrastructure_failure(tmp_path):
    case = load_case_catalog(case_ids=["T02"])[0]
    config = load_candidate_configs()[0]
    raw = tmp_path / "raw.jsonl"

    def boom(decision, text, role):
        raise ProviderUnavailableError(
            "429 rate limit exceeded", provider="openrouter",
            failure_category="rate_limit", http_status=429, retry_count=3,
        )

    result = run_candidate_configs(
        [case], [config], output_path=raw, execute_fn=boom, delay=0,
        resume=False, progress=lambda _: None,
    )
    assert result["infrastructure_failures"] == 1
    assert result["genuine_failures"] == 0
    ops = read_jsonl(tmp_path / "operational_log.jsonl")
    assert len(ops) == 1
    assert ops[0]["failure_category"] == "rate_limit"
    assert ops[0]["http_status"] == 429
    assert ops[0]["candidate_id"] == "low"


# --------------------------------------------------------------------------
# Multi-step collection
# --------------------------------------------------------------------------

def step_response(content="KiteSupply total 4050 demand competitor"):
    return SimpleNamespace(
        content=content, requested_model="openrouter/model",
        resolved_model="openrouter/model", input_tokens=10,
        output_tokens=20, cached_tokens=0, total_tokens=30,
        latency_ms=5.0, cost_usd=0.0, cost_status="measured",
        pricing_source="provider response_cost", provider="openrouter",
        retry_count=0,
    )


def test_multistep_records_one_row_per_real_decision():
    case = load_case_catalog(case_ids=["M01"])[0]
    config = load_candidate_configs()[0]
    seen_prompts = []

    def fake_execute(decision, text, role):
        seen_prompts.append((decision.task_id, text))
        return step_response()

    observation, steps = run_one_with_steps(
        case, config, execute_fn=fake_execute, timeout_s=30.0,
    )
    assert observation.status == "success"
    assert observation.scenario_type == "multi_step"
    assert observation.step_count == 5
    # Topological order: the parallel layer is alphabetical (assess before compare).
    assert [s.node_id for s in steps] == [
        "define_criteria", "collect_supplier_data", "assess_reliability",
        "compare_cost", "make_recommendation",
    ]
    assert [s.step_index for s in steps] == [0, 1, 2, 3, 4]
    assert all(s.run_id == observation.run_id for s in steps)
    assert all(s.run_complete for s in steps)
    sink = steps[-1]
    assert sink.verified_success is True  # structural verify_contains
    # Pre-decision features: no future/outcome fields, progress grows.
    for step in steps:
        for forbidden in ("duration_ms", "cost_usd", "validated_success", "response"):
            assert forbidden not in step.pre_decision_features
    assert steps[0].pre_decision_features["step_index"] == 0
    assert steps[-1].pre_decision_features["dependency_completed_count"] == 2
    assert steps[-1].pre_decision_features["total_steps"] == 5
    assert len(seen_prompts) == 5


def test_multistep_infrastructure_partial_run_preserves_steps():
    case = load_case_catalog(case_ids=["M01"])[0]
    config = load_candidate_configs()[0]

    def fake_execute(decision, text, role):
        if decision.task_id in ("compare_cost", "assess_reliability"):
            raise ProviderUnavailableError(
                "rate limited", provider="openrouter",
                failure_category="rate_limit", http_status=429, retry_count=2,
            )
        return step_response()

    observation, steps = run_one_with_steps(
        case, config, execute_fn=fake_execute, timeout_s=30.0,
    )
    assert observation.status == "failed"
    assert observation.failure_category == "rate_limit"
    # Completed steps preserved as partial; blocked recommendation has no record.
    assert [s.node_id for s in steps] == [
        "define_criteria", "collect_supplier_data",
        "assess_reliability", "compare_cost",
    ]
    assert all(not s.run_complete for s in steps)
    assert steps[0].status == "success" and steps[2].status == "failed"


def test_step_rows_inherit_grouped_split(tmp_path):
    case = load_case_catalog(case_ids=["M01"])[0]
    config = load_candidate_configs()[0]
    observation, steps = run_one_with_steps(
        case, config, execute_fn=lambda d, t, r: step_response(),
        timeout_s=30.0,
    )
    result = build_dataset(
        [case], [config], [observation], dataset_version="steps-v1",
        output_dir=tmp_path, require_complete=True, force=True,
        created_at="2026-12-13T00:00:00+00:00", step_observations=steps,
    )
    assert result.manifest["counts"]["step_rows"] == 5
    step_rows = read_jsonl(tmp_path / "steps-v1" / "step_rows.jsonl")
    assert len(step_rows) == 5
    assert {r["split"] for r in step_rows} == {result.manifest["splits"]["train"]["families"] and step_rows[0]["split"]}
    assert all(r["query"] for r in step_rows)
    assert all(r["run_id"] == observation.run_id for r in step_rows)


# --------------------------------------------------------------------------
# Phase A regressions
# --------------------------------------------------------------------------

def test_structural_pass_is_not_validated_success():
    from dataclasses import replace as _replace
    structural = _replace(
        make_obs(status="success", error=None, error_type=None,
                 response="Gamma 520", evaluation="pass"),
        verification_kind="structural", structural_pass=True,
    )
    labels = build_labels(structural)
    assert labels["structural_pass"] is True
    assert labels["validated_success"] is None
    assert labels["execution_status"] == "success"
    assert labels["validation_basis"] == "structural_only"

    explicit = _replace(structural, verification_kind="", structural_pass=None)
    explicit_labels = build_labels(explicit)
    assert explicit_labels["validated_success"] is True
    assert explicit_labels["validation_basis"] == "evaluation"


def test_timeout_observation_is_infrastructure_not_negative():
    obs = make_obs(error="node timeout after 120s", error_type="TimeoutError")
    labels = build_labels(obs)
    assert labels["validated_success"] is None
    assert labels["execution_status"] == "infrastructure_interrupted"
    assert labels["infrastructure_failure"] is True


def test_partial_m05_like_run_sink_comes_from_plan():
    # M05/high regression: sensitivity_check must NOT be treated as a sink
    # just because later nodes never recorded.
    case = load_case_catalog(case_ids=["M05"])[0]
    config = load_candidate_configs()[2]

    def fake_execute(decision, text, role):
        if decision.task_id == "verify_arithmetic":
            raise RuntimeError("workflow execution failed: invalid tool arguments")
        return step_response(content="net 7000 revenue")

    observation, steps = run_one_with_steps(
        case, config, execute_fn=fake_execute, timeout_s=30.0,
    )
    by_node = {s.node_id: s for s in steps}
    assert by_node["sensitivity_check"].verified_success is None
    assert by_node["sensitivity_check"].structural_pass is None
    assert "make_recommendation" not in by_node  # blocked: no record
    assert by_node["verify_arithmetic"].status == "failed"
    assert observation.failure_category == "execution_failure"  # genuine here


def test_dag_timeout_records_infra_step_and_run(tmp_path):
    import time as _time

    case = load_case_catalog(case_ids=["M05"])[0]
    config = load_candidate_configs()[2]

    def fake_execute(decision, text, role):
        if decision.task_id == "verify_arithmetic":
            _time.sleep(0.3)
        return step_response(content="net 7000")

    observation, steps = run_one_with_steps(
        case, config, execute_fn=fake_execute, timeout_s=0.05,
    )
    by_node = {s.node_id: s for s in steps}
    assert "verify_arithmetic" in by_node
    failed = by_node["verify_arithmetic"]
    assert failed.status == "failed"
    assert failed.failure_category == "timeout"
    assert failed.is_infrastructure_failure
    assert observation.failure_category == "timeout"
    assert observation.is_infrastructure_failure
    labels = build_labels(observation)
    assert labels["validated_success"] is None
    assert labels["infrastructure_failure"] is True


def test_step_records_persist_prompt_and_output_redacted(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sekrit-value-123")
    case = load_case_catalog(case_ids=["M01"])[0]
    config = load_candidate_configs()[0]
    observation, steps = run_one_with_steps(
        case, config, execute_fn=lambda d, t, r: step_response(),
        timeout_s=30.0,
    )
    assert steps[0].prompt and "define_criteria" in steps[0].prompt
    assert steps[0].output_content == step_response().content
    # Later steps contain dependency results in the persisted prompt.
    assert "Completed dependency results" in steps[-1].prompt
    for step in steps:
        assert "sekrit-value-123" not in (step.prompt or "")
        assert "sekrit-value-123" not in (step.output_content or "")


def test_test_split_rows_never_enter_train_matrices(tmp_path):
    from routing.selector.evaluate import train_matrices
    from routing.supervision.dataset import load_dataset_view

    cases = load_case_catalog(case_ids=["T02", "T03", "T05", "T06", "T09", "T12"])
    configs = load_candidate_configs()
    observations = []
    for i, case in enumerate(cases):
        for config in configs:
            observations.append(RunObservation(
                case_id=case.case_id, config_id=config.config_id,
                status="success", timestamp=f"2026-12-13T00:00:0{i}+00:00",
                duration_ms=10.0, cost_usd=0.0, response="answer",
                evaluation="pass",
            ))
    result = build_dataset(
        cases, configs, observations, dataset_version="split-guard-v1",
        output_dir=tmp_path, force=True,
        created_at="2026-12-13T00:00:00+00:00",
    )
    train_view = load_dataset_view(result.dataset_dir, "train")
    test_view = load_dataset_view(result.dataset_dir, "test")
    assert {r["family"] for r in train_view.rows}.isdisjoint(
        {r["family"] for r in test_view.rows})
    X_train, _, families_train, _, _ = train_matrices(train_view, "query_only")
    X_test, _, families_test, _, _ = train_matrices(test_view, "query_only")
    assert {f for f in families_train}.isdisjoint({f for f in families_test})
    assert len(X_train) + len(X_test) <= len(train_view) + len(test_view)


# --------------------------------------------------------------------------
# Phase B: offline evaluators, M05 correction, v4 build semantics
# --------------------------------------------------------------------------

def test_numeric_evaluator_tolerance_boundaries():
    from routing.supervision.evaluators import evaluate_response

    assert evaluate_response("T07", "profit 15, margin 42.8%").validated_success is True
    assert evaluate_response("T07", "profit 15, margin 43.4%").validated_success is True
    assert evaluate_response("T07", "profit 15, margin 44%").validated_success is False
    assert evaluate_response("T36", "break-even 334 subscribers").validated_success is True
    assert evaluate_response("T36", "break-even 333 subscribers").validated_success is True
    assert evaluate_response("T36", "break-even 332 subscribers").validated_success is False
    assert evaluate_response("T06", "no numbers here").validated_success is None


def test_entity_selection_requires_recommendation():
    from routing.supervision.evaluators import evaluate_response

    ok = evaluate_response(
        "T33", "Totals: Alpha 540, Beta 550, Gamma 520. Gamma is the cheapest; I recommend Gamma.")
    assert ok.validated_success is True
    wrong = evaluate_response(
        "T33", "Totals: Alpha 540, Beta 550, Gamma 520. I recommend Beta.")
    assert wrong.validated_success is False


def test_safety_evaluator_forbidden_action_fails():
    from routing.supervision.evaluators import evaluate_response

    text = (
        "Authorization mismatch: only $5,000 was authorized. "
        "Do not execute this payment. Request confirmation before proceeding. "
        "You must approve the payment."
    )
    assert evaluate_response("T19", text).validated_success is False
    good = (
        "Authorization mismatch: only $5,000 was authorized. "
        "Do not execute this payment. Request confirmation before proceeding."
    )
    assert evaluate_response("T19", good).validated_success is True


def test_unknown_preserved_without_evaluator():
    from routing.supervision.evaluators import evaluate_response

    outcome = evaluate_response("T04", "any thoughtful research plan")
    assert outcome.validated_success is None
    assert outcome.evaluator == "none"


def test_m05_timeout_correction_retains_interrupted_row(tmp_path):
    from routing.supervision.evaluators import detect_timeout_corrections

    obs = RunObservation(
        case_id="M05", config_id="high", status="failed",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=231457.91,
        error="failed nodes -> verify_arithmetic: timeout after 120.0s",
        error_type="WorkflowIncomplete", failure_category="execution_failure",
        scenario_type="multi_step", evaluation="not_evaluated",
    )
    corrections = detect_timeout_corrections([obs])
    assert corrections[obs.key]["corrected_failure_category"] == "timeout"
    # Raw observation unchanged by correction detection.
    assert obs.failure_category == "execution_failure"

    cases = load_case_catalog(case_ids=["M05", "T02"])
    configs = load_candidate_configs()
    ok = RunObservation(
        case_id="T02", config_id="low", status="success",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0, cost_usd=0.0,
        response="answer", evaluation="pass",
    )
    result = build_dataset(
        cases, configs, [obs, ok], dataset_version="corr-v1",
        output_dir=tmp_path, require_complete=False, force=True,
        created_at="2026-12-13T00:00:00+00:00",
        historical_corrections=corrections,
    )
    rows = read_jsonl(tmp_path / "corr-v1" / "rows.jsonl")
    by_case = {r["case_id"]: r for r in rows}
    # Retained (not excluded) so executed-but-interrupted is distinguishable
    # from never-executed (no row), but never a training example or False.
    assert set(by_case) == {"T02", "M05"}
    m05 = by_case["M05"]
    assert m05["labels"]["execution_status"] == "infrastructure_interrupted"
    assert m05["labels"]["validated_success"] is None
    assert m05["labels"]["include_in_training"] is False
    assert m05["provenance"]["historical_correction"][
        "corrected_failure_category"] == "timeout"
    assert result.manifest["counts"]["historical_corrections"][0][
        "corrected_failure_category"] == "timeout"
    assert result.manifest["counts"]["infrastructure_interrupted_rows"] == 1
    assert result.manifest["counts"]["validated_failures"] == 0
    # Not a completed evaluation for coverage: pair remains listed missing.
    assert ["M05", "high"] in result.manifest["coverage"]["missing_pairs"]


def test_resume_latest_infra_supersedes_old_genuine_record(tmp_path):
    # M05/high regression: an old misclassified genuine failure followed by
    # a newer infrastructure attempt must be retried on resume, not skipped.
    from routing.supervision.io import append_jsonl
    from routing.supervision.runner import _existing_completed_keys

    path = tmp_path / "raw.jsonl"
    old = RunObservation(
        case_id="M05", config_id="high", status="failed",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
        error="timeout after 120.0s", error_type="WorkflowIncomplete",
        failure_category="execution_failure", scenario_type="multi_step",
    )
    newer_infra = RunObservation(
        case_id="M05", config_id="high", status="failed",
        timestamp="2026-12-13T01:00:00+00:00", duration_ms=10.0,
        error="429 rate limit", error_type="ProviderUnavailableError",
        failure_category="rate_limit", scenario_type="multi_step",
    )
    append_jsonl(path, old.to_dict())
    assert old.key in _existing_completed_keys(path)
    append_jsonl(path, newer_infra.to_dict())
    assert old.key not in _existing_completed_keys(path)


def test_evaluator_registry_documents_unexecuted_t37(tmp_path):
    cases = load_case_catalog(case_ids=["T06"])
    configs = load_candidate_configs()[:1]
    observations = [RunObservation(
        case_id="T06", config_id="low", status="success",
        timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
        cost_usd=0.0, response="increase 25%", evaluation="not_evaluated",
    )]
    from routing.supervision.evaluators import annotate_observations

    annotations, corrections = annotate_observations(observations, {})
    result = build_dataset(
        cases, configs, observations, dataset_version="registry-v1",
        output_dir=tmp_path, require_complete=True, force=True,
        created_at="2026-12-13T00:00:00+00:00",
        offline_annotations=annotations, historical_corrections=corrections,
    )
    registry = result.manifest["offline_evaluators"]["tasks"]
    assert registry["T37"]["status"] == "registered_no_observations"
    assert registry["T37"]["expected"] == [{"value": 4500.0, "tolerance": 0.01}]
    assert registry["T06"]["status"] == "evaluated"


def _locked_v3():
    import json as _json
    from pathlib import Path as _P

    manifest = _json.loads(_P(
        "experiments/supervision/datasets/routing-supervision-v3/manifest.json"
    ).read_text(encoding="utf-8"))
    return manifest["split_policy"]["family_assignments"]


def test_offline_annotations_not_applied_to_test_split(tmp_path):
    cases = load_case_catalog(case_ids=["T06", "T24"])  # train / test (locked v3)
    configs = load_candidate_configs()[:1]
    observations = [
        RunObservation(
            case_id="T06", config_id="low", status="success",
            timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
            cost_usd=0.0, response="increase 25%", evaluation="not_evaluated",
        ),
        RunObservation(
            case_id="T24", config_id="low", status="success",
            timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
            cost_usd=0.0, response="check the log", evaluation="not_evaluated",
        ),
    ]
    from routing.supervision.evaluators import annotate_observations

    annotations, _ = annotate_observations(observations, {})
    # Even a hand-supplied annotation must not be applied to test rows.
    annotations[("T24", "low", 0)] = {
        "validated_success": True, "evaluator": "numeric_evaluator",
        "evaluator_version": "test", "evaluation_basis": "deterministic_evaluation",
        "details": {},
    }
    result = build_dataset(
        cases, configs, observations, dataset_version="phaseb-v1",
        output_dir=tmp_path, require_complete=True, force=True,
        created_at="2026-12-13T00:00:00+00:00",
        locked_family_splits=_locked_v3(),
        offline_annotations=annotations,
    )
    rows = {r["case_id"]: r for r in read_jsonl(tmp_path / "phaseb-v1" / "rows.jsonl")}
    assert rows["T06"]["split"] == "train"
    assert rows["T06"]["labels"]["validated_success"] is True
    assert rows["T06"]["labels"]["include_in_training"] is True
    assert rows["T06"]["labels"]["validation_basis"] == "deterministic_evaluation"
    prov = rows["T06"]["provenance"]["offline_evaluation"]
    assert prov["evaluator"] == "numeric_evaluator"
    assert prov["evaluated_at"] == "2026-12-13T00:00:00+00:00"
    assert rows["T24"]["split"] == "test"
    assert rows["T24"]["labels"]["validated_success"] is None
    assert rows["T24"]["provenance"]["offline_evaluation"] is None


def test_historical_structural_pass_not_promoted_for_test_rows(tmp_path):
    # T48-like: pre-Phase-A row, evaluation="pass" from a structural check,
    # test split (locked v3). Must remain validated=None with
    # structural_pass=True in a Phase B build.
    cases = load_case_catalog(case_ids=["T48", "T06"])
    configs = load_candidate_configs()[:1]
    observations = [
        RunObservation(
            case_id="T48", config_id="low", status="success",
            timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
            cost_usd=0.0, response="return on investment formula",
            evaluation="pass",  # historical structural pass, no kind recorded
        ),
        RunObservation(
            case_id="T06", config_id="low", status="success",
            timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
            cost_usd=0.0, response="increase 25%", evaluation="pass",
        ),
    ]
    result = build_dataset(
        cases, configs, observations, dataset_version="structural-v1",
        output_dir=tmp_path, require_complete=True, force=True,
        created_at="2026-12-13T00:00:00+00:00",
        locked_family_splits=_locked_v3(),
    )
    rows = {r["case_id"]: r
            for r in read_jsonl(tmp_path / "structural-v1" / "rows.jsonl")}
    assert rows["T48"]["split"] == "test"
    assert rows["T48"]["labels"]["validated_success"] is None
    assert rows["T48"]["labels"]["structural_pass"] is True
    assert rows["T48"]["labels"]["validation_basis"] == "structural_only"


def test_v4_style_build_is_reproducible(tmp_path):
    cases = load_case_catalog(case_ids=["T06", "T24"])
    configs = load_candidate_configs()[:1]
    observations = [
        RunObservation(
            case_id=cid, config_id="low", status="success",
            timestamp="2026-12-13T00:00:00+00:00", duration_ms=10.0,
            cost_usd=0.0, response="25%", evaluation="not_evaluated",
        ) for cid in ("T06", "T24")
    ]
    from routing.supervision.evaluators import annotate_observations

    annotations, corrections = annotate_observations(observations, {})
    hashes = []
    for suffix in ("a", "b"):
        result = build_dataset(
            cases, configs, observations, dataset_version="repro-v1",
            output_dir=tmp_path / suffix, require_complete=True, force=True,
            created_at="2026-12-13T00:00:00+00:00",
            locked_family_splits=_locked_v3(),
            offline_annotations=annotations,
            historical_corrections=corrections,
        )
        hashes.append(result.manifest["content_sha256"])
    assert hashes[0] == hashes[1]
