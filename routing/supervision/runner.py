"""Run candidate configurations on training cases.

Every attempt is appended immediately to a raw JSONL ledger, including failed
attempts with their measured duration. The dataset builder consumes this
ledger; it never invents an outcome for a missing ``case x config`` pair.

The default executor is :func:`routing.route_executor.execute_route`, but tests
can inject a fake executor to run the whole pipeline offline.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterable

from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision
from routing.supervision.io import (
    DEFAULT_RAW_RUNS_FILE,
    append_jsonl,
    display_path,
    read_jsonl,
    utc_now,
)
from routing.supervision.observations import normalize_observation
from routing.supervision.types import (
    CandidateConfig,
    RunObservation,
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
    executor = execute_fn or _default_execute()
    decision = decision_for(case, config)
    requested_model = _requested_model(config)
    source = source or display_path(DEFAULT_RAW_RUNS_FILE)

    started = time.perf_counter()
    try:
        response = _execute_with_timeout(
            executor,
            decision,
            case.text,
            "supervision",
            timeout_s,
        )
    except Exception as error:  # noqa: BLE001 - failures are supervision data
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        return RunObservation(
            case_id=case.case_id,
            config_id=config.config_id,
            status="failed",
            timestamp=utc_now(),
            duration_ms=duration_ms,
            cost_usd=None,
            response=None,
            error=str(error),
            error_type=type(error).__name__,
            evaluation="not_evaluated",
            repeat_index=repeat_index,
            requested_model=requested_model,
            run_batch_id=batch_id,
            source=source,
        )

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    return RunObservation(
        case_id=case.case_id,
        config_id=config.config_id,
        status="success",
        timestamp=utc_now(),
        duration_ms=duration_ms,
        cost_usd=getattr(response, "cost_usd", None),
        response=getattr(response, "content", None),
        error=None,
        error_type=None,
        evaluation="not_evaluated",
        repeat_index=repeat_index,
        input_tokens=int(getattr(response, "input_tokens", 0) or 0),
        output_tokens=int(getattr(response, "output_tokens", 0) or 0),
        total_tokens=int(getattr(response, "total_tokens", 0) or 0),
        provider_latency_ms=getattr(response, "latency_ms", None),
        requested_model=getattr(response, "requested_model", requested_model),
        resolved_model=getattr(response, "resolved_model", None),
        run_batch_id=batch_id,
        source=source,
    )


def _existing_successful_keys(path: Path | str) -> set[tuple[str, str, int]]:
    keys: set[tuple[str, str, int]] = set()
    for record in read_jsonl(path):
        try:
            observation = normalize_observation(record)
        except ValueError:
            continue
        if observation.status == "success":
            keys.add(observation.key)
    return keys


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
) -> dict[str, Any]:
    """Run the full case x config matrix and append observations.

    With ``resume=True`` (the default) pairs that already have a successful
    observation are skipped, while previously failed pairs are retried. This
    makes it safe to fill in rate-limit failures without duplicating successes.
    """
    if repeats < 1:
        raise ValueError("repeats must be >= 1.")
    if delay < 0:
        raise ValueError("delay must be >= 0.")

    case_list = list(cases)
    config_list = list(configs)
    if not case_list or not config_list:
        raise ValueError("At least one case and one candidate config are required.")

    batch_id = batch_id or f"supervision-{utc_now()}"
    output_path = Path(output_path)
    source = display_path(output_path)
    skip_keys = _existing_successful_keys(output_path) if resume else set()
    observations: list[RunObservation] = []

    for repeat_index in range(repeats):
        for config in config_list:
            for case in case_list:
                key = (case.case_id, config.config_id, repeat_index)
                if key in skip_keys:
                    progress(
                        f"{case.case_id} | {config.config_id} | repeat {repeat_index}: "
                        "already successful, skipped"
                    )
                    continue

                observation = run_one(
                    case,
                    config,
                    execute_fn=execute_fn,
                    batch_id=batch_id,
                    repeat_index=repeat_index,
                    source=source,
                    timeout_s=timeout_s,
                )
                append_jsonl(output_path, observation.to_dict())
                observations.append(observation)
                progress(
                    f"{case.case_id} | {config.config_id} | repeat {repeat_index} -> "
                    f"{observation.status} ({observation.duration_ms} ms)"
                )

                if delay > 0 and not (
                    config is config_list[-1]
                    and case is case_list[-1]
                    and repeat_index == repeats - 1
                ):
                    sleep_fn(delay)

    succeeded = sum(1 for observation in observations if observation.status == "success")
    return {
        "batch_id": batch_id,
        "output_path": display_path(output_path),
        "attempted": len(observations),
        "succeeded": succeeded,
        "failed": len(observations) - succeeded,
        "skipped": len(case_list) * len(config_list) * repeats - len(observations),
        "observations": [observation.to_dict() for observation in observations],
    }
