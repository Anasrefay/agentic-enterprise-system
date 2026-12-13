"""Run candidate configurations on training cases.

Every attempt is appended immediately to a raw JSONL ledger. Infrastructure
failures (rate limits, invalid/quota-exhausted keys, outages) are *also*
appended to a separate operational log and are flagged on the observation so
the dataset builder can exclude them from ML labels -- the batch keeps going
and can resume them later. Genuine execution failures are completed
evaluations and are skipped on resume.

The default executor is :func:`routing.route_executor.execute_route`, but tests
can inject a fake executor to run the whole pipeline offline.
"""

from __future__ import annotations

import os
import queue
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterable

from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision
from routing.supervision.failures import (
    classify_observation,
    exception_details,
    operational_record,
)
from routing.supervision.io import (
    DEFAULT_OPS_LOG_FILE,
    DEFAULT_RAW_RUNS_FILE,
    DEFAULT_STEPS_FILE,
    append_jsonl,
    display_path,
    read_jsonl,
    utc_now,
)
from routing.supervision.observations import normalize_observation
from routing.supervision.types import (
    CandidateConfig,
    RunObservation,
    StepObservation,
    TrainingCase,
)


DIFFICULTY_TO_RISK = {
    "easy": "low",
    "medium": "medium",
    "hard": "high",
}

ExecuteFn = Callable[[RouteDecision, str, str], Any]


def _default_execute() -> ExecuteFn:
    from routing.route_executor import execute_route

    return execute_route


def _requested_model(config: CandidateConfig) -> str | None:
    try:
        from routing.model_adapter import MODEL_CONFIG

        return MODEL_CONFIG["models"][config.model_alias]["model"]
    except Exception:
        return None


def _redact_secrets(text: str) -> str:
    """Strip any configured API key value from stored error text."""
    from routing.model_adapter import PROVIDER_ENV_VARS

    for names in PROVIDER_ENV_VARS.values():
        for name in names:
            value = (os.environ.get(name) or "").strip()
            if value:
                text = text.replace(value, "***")
    return text


def decision_for(case: TrainingCase, config: CandidateConfig) -> RouteDecision:
    """Build a decision that selects exactly the candidate configuration."""
    base = make_route_decision(
        task_id=case.case_id,
        task_category=case.category,
        risk_level=DIFFICULTY_TO_RISK[case.difficulty],
    )
    return replace(
        base,
        selected_model=config.model_alias,
        reason=(
            f"Supervision run selected candidate '{config.config_id}' "
            f"({config.model_alias}) for case '{case.case_id}'."
        ),
        policy_version=config.candidate_version,
    )


def structural_evaluation(case: TrainingCase, content: str | None) -> str:
    """``pass``/``fail`` from ``verify_contains`` checks, else not_evaluated."""
    if not case.verify_contains:
        return "not_evaluated"
    haystack = (content or "").lower()
    return "pass" if all(n.lower() in haystack for n in case.verify_contains) else "fail"


def _execute_with_timeout(
    executor: ExecuteFn,
    decision: RouteDecision,
    text: str,
    role: str,
    timeout_s: float | None,
) -> Any:
    """Run the executor, turning a provider hang into a labelled timeout."""
    if not timeout_s or timeout_s <= 0:
        return executor(decision, text, role)

    results: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            results.put((True, executor(decision, text, role)))
        except BaseException as error:  # noqa: BLE001 - forwarded to caller
            results.put((False, error))

    thread = threading.Thread(
        target=worker,
        name=f"supervision-{decision.task_id}",
        daemon=True,
    )
    thread.start()
    try:
        ok, value = results.get(timeout=timeout_s)
    except queue.Empty as error:
        raise TimeoutError(
            f"Candidate call exceeded the {timeout_s:g}s supervision timeout."
        ) from error

    if ok:
        return value
    if isinstance(value, BaseException):
        raise value
    raise RuntimeError(f"Candidate executor failed: {value!r}")


def _new_ids() -> tuple[str, str]:
    return uuid.uuid4().hex, uuid.uuid4().hex


def run_one_with_steps(
    case: TrainingCase,
    config: CandidateConfig,
    *,
    execute_fn: ExecuteFn | None = None,
    batch_id: str = "",
    repeat_index: int = 0,
    source: str = "",
    timeout_s: float | None = 180.0,
    run_id: str = "",
    attempt_id: str = "",
) -> tuple[RunObservation, list[StepObservation]]:
    """Run one ``(case, config)`` pair; also return step records if any."""
    run_id, attempt_id = run_id or uuid.uuid4().hex, attempt_id or uuid.uuid4().hex
    source = source or display_path(DEFAULT_RAW_RUNS_FILE)

    if case.scenario_type == "multi_step":
        from routing.supervision.multistep import run_workflow_candidate

        observation, steps = run_workflow_candidate(
            case, config,
            execute_fn=execute_fn,
            batch_id=batch_id,
            repeat_index=repeat_index,
            source=source,
            node_timeout_s=timeout_s if timeout_s and timeout_s > 0 else 180.0,
            run_id=run_id,
        )
        return replace(
            observation, attempt_id=attempt_id,
            error=_redact_secrets(observation.error) if observation.error else None,
        ), steps

    executor = execute_fn or _default_execute()
    decision = decision_for(case, config)
    requested_model = _requested_model(config)

    started = time.perf_counter()
    try:
        response = _execute_with_timeout(
            executor, decision, case.text, "supervision", timeout_s,
        )
    except Exception as error:  # noqa: BLE001 - failures are supervision data
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        details = exception_details(error)
        observation = RunObservation(
            case_id=case.case_id,
            config_id=config.config_id,
            status="failed",
            timestamp=utc_now(),
            duration_ms=duration_ms,
            cost_usd=None,
            cost_status="unavailable",
            response=None,
            error=_redact_secrets(str(error)),
            error_type=type(error).__name__,
            evaluation="not_evaluated",
            repeat_index=repeat_index,
            requested_model=requested_model,
            run_batch_id=batch_id,
            source=source,
            task_id=case.case_id,
            run_id=run_id,
            attempt_id=attempt_id,
            provider=details.get("provider") or config.provider,
            failure_category=details.get("failure_category"),
            http_status=details.get("http_status"),
            retry_count=int(details.get("retry_count") or 0),
            recovery_status="unresolved",
            scenario_type=case.scenario_type,
        )
        if not observation.is_infrastructure_failure:
            observation = replace(observation, recovery_status="not_required")
        return observation, []

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    content = getattr(response, "content", None)
    cost = getattr(response, "cost_usd", None)
    evaluation = structural_evaluation(case, content)
    is_structural = bool(case.verify_contains)
    structural_pass = (
        (evaluation == "pass") if is_structural else None
    )
    observation = RunObservation(
        case_id=case.case_id,
        config_id=config.config_id,
        status="success",
        timestamp=utc_now(),
        duration_ms=duration_ms,
        cost_usd=cost,
        cost_status=getattr(response, "cost_status", "") or (
            "measured" if cost is not None else "unavailable"),
        pricing_source=getattr(response, "pricing_source", "") or "",
        response=content,
        error=None,
        error_type=None,
        evaluation=evaluation,
        structural_pass=structural_pass,
        verification_kind="structural" if is_structural else "",
        repeat_index=repeat_index,
        input_tokens=int(getattr(response, "input_tokens", 0) or 0),
        output_tokens=int(getattr(response, "output_tokens", 0) or 0),
        cached_tokens=int(getattr(response, "cached_tokens", 0) or 0),
        total_tokens=int(getattr(response, "total_tokens", 0) or 0),
        provider_latency_ms=getattr(response, "latency_ms", None),
        requested_model=getattr(response, "requested_model", requested_model),
        resolved_model=getattr(response, "resolved_model", None),
        provider=getattr(response, "provider", "") or config.provider,
        retry_count=int(getattr(response, "retry_count", 0) or 0),
        recovery_status="recovered" if int(getattr(response, "retry_count", 0) or 0) else "",
        run_batch_id=batch_id,
        source=source,
        task_id=case.case_id,
        run_id=run_id,
        attempt_id=attempt_id,
        scenario_type=case.scenario_type,
        step_count=1,
    )
    return observation, []


def run_one(
    case: TrainingCase,
    config: CandidateConfig,
    *,
    execute_fn: ExecuteFn | None = None,
    batch_id: str = "",
    repeat_index: int = 0,
    source: str = "",
    timeout_s: float | None = 180.0,
) -> RunObservation:
    """Run one ``(case, config)`` pair and record success or failure."""
    observation, _ = run_one_with_steps(
        case, config, execute_fn=execute_fn, batch_id=batch_id,
        repeat_index=repeat_index, source=source, timeout_s=timeout_s,
    )
    return observation


def _existing_completed_keys(path: Path | str) -> set[tuple[str, str, int]]:
    """Keys with a completed evaluation (success or genuine failure).

    Infrastructure failures are *not* completed evaluations, so they are
    retried on resume; everything else is skipped to avoid duplicates.
    """
    # Latest record per key wins (append-only ledger is chronological): a
    # newer infrastructure attempt must supersede an older record, even if
    # that older record was misclassified when it was written (M05/high).
    latest: dict[tuple[str, str, int], RunObservation] = {}
    for record in read_jsonl(path):
        try:
            observation = normalize_observation(record)
        except ValueError:
            continue
        latest[observation.key] = observation
    return {
        key for key, observation in latest.items()
        if observation.status == "success"
        or not observation.is_infrastructure_failure
    }


def _existing_successful_keys(path: Path | str) -> set[tuple[str, str, int]]:
    return _existing_completed_keys(path)


def run_candidate_configs(
    cases: Iterable[TrainingCase],
    configs: Iterable[CandidateConfig],
    *,
    output_path: Path | str = DEFAULT_RAW_RUNS_FILE,
    batch_id: str = "",
    repeats: int = 1,
    delay: float = 0.0,
    execute_fn: ExecuteFn | None = None,
    resume: bool = True,
    timeout_s: float | None = 180.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    progress: Callable[[str], None] = print,
    ops_path: Path | str | None = None,
    steps_path: Path | str | None = None,
    spend_cap_usd: float | None = None,
) -> dict[str, Any]:
    """Run the full case x config matrix and append observations.

    With ``resume=True`` (the default) pairs that already have a completed
    evaluation are skipped; infrastructure-interrupted pairs are retried.
    Infrastructure attempts are appended to the operational log (sibling
    ``operational_log.jsonl`` by default) and never abort the batch.
    ``spend_cap_usd`` stops the batch cleanly once measured spend reaches it.
    """
    if repeats < 1:
        raise ValueError("repeats must be >= 1.")
    if delay < 0:
        raise ValueError("delay must be >= 0.")
    if spend_cap_usd is not None and spend_cap_usd < 0:
        raise ValueError("spend_cap_usd must be >= 0.")

    case_list = list(cases)
    config_list = list(configs)
    if not case_list or not config_list:
        raise ValueError("At least one case and one candidate config are required.")

    batch_id = batch_id or f"supervision-{utc_now()}"
    output_path = Path(output_path)
    ops_path = Path(ops_path) if ops_path else output_path.with_name(
        DEFAULT_OPS_LOG_FILE.name)
    steps_path = Path(steps_path) if steps_path else output_path.with_name(
        DEFAULT_STEPS_FILE.name)
    source = display_path(output_path)
    skip_keys = _existing_completed_keys(output_path) if resume else set()
    observations: list[RunObservation] = []
    step_records: list[StepObservation] = []
    infrastructure_failures = 0
    measured_spend = 0.0
    stopped_early = False

    total_pairs = len(case_list) * len(config_list) * repeats
    for repeat_index in range(repeats):
        if stopped_early:
            break
        for config in config_list:
            if stopped_early:
                break
            for case in case_list:
                key = (case.case_id, config.config_id, repeat_index)
                if key in skip_keys:
                    progress(
                        f"{case.case_id} | {config.config_id} | repeat {repeat_index}: "
                        "already completed, skipped"
                    )
                    continue
                if spend_cap_usd is not None and measured_spend >= spend_cap_usd:
                    progress(
                        f"Spend cap {spend_cap_usd} USD reached "
                        f"({measured_spend:.6f} USD); stopping batch cleanly."
                    )
                    stopped_early = True
                    break

                observation, steps = run_one_with_steps(
                    case, config,
                    execute_fn=execute_fn,
                    batch_id=batch_id,
                    repeat_index=repeat_index,
                    source=source,
                    timeout_s=timeout_s,
                )
                append_jsonl(output_path, observation.to_dict())
                for step in steps:
                    append_jsonl(steps_path, step.to_dict())
                observations.append(observation)
                step_records.extend(steps)

                if observation.is_infrastructure_failure:
                    infrastructure_failures += 1
                    append_jsonl(ops_path, operational_record(observation))
                if observation.cost_usd is not None:
                    measured_spend += float(observation.cost_usd)

                suffix = ""
                if observation.failure_category:
                    suffix = f" [{observation.failure_category}]"
                progress(
                    f"{case.case_id} | {config.config_id} | repeat {repeat_index} -> "
                    f"{observation.status}{suffix} ({observation.duration_ms} ms)"
                )

                if delay > 0 and not (
                    config is config_list[-1]
                    and case is case_list[-1]
                    and repeat_index == repeats - 1
                ):
                    sleep_fn(delay)

    succeeded = sum(1 for o in observations if o.status == "success")
    genuine_failures = sum(
        1 for o in observations
        if o.status == "failed" and not o.is_infrastructure_failure
    )
    return {
        "batch_id": batch_id,
        "output_path": display_path(output_path),
        "ops_path": display_path(ops_path),
        "steps_path": display_path(steps_path),
        "attempted": len(observations),
        "succeeded": succeeded,
        "failed": len(observations) - succeeded,
        "genuine_failures": genuine_failures,
        "infrastructure_failures": infrastructure_failures,
        "step_records": len(step_records),
        "measured_spend_usd": round(measured_spend, 10),
        "spend_cap_usd": spend_cap_usd,
        "stopped_early": stopped_early,
        "skipped": total_pairs - len(observations),
        "observations": [o.to_dict() for o in observations],
    }
