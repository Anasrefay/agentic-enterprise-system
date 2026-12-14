"""Separate infrastructure failures from genuine execution failures.

Infrastructure failures (rate limits, invalid/quota-exhausted keys, provider
outages, network/timeout) are preserved in the operational attempt log but
must never become negative ML labels: they say nothing about how the
candidate configuration would have performed. Genuine execution failures
(invalid tool arguments, workflow/business-logic/verification failures) are
meaningful training observations and stay in the dataset.
"""

from __future__ import annotations

from typing import Any

from routing.provider_errors import (
    INFRASTRUCTURE_CATEGORIES,
    classify_error,
    extract_http_status,
    is_infrastructure,
)
from routing.supervision.types import RunObservation, StepObservation

__all__ = [
    "INFRASTRUCTURE_CATEGORIES",
    "classify_error",
    "classify_observation",
    "classify_step",
    "is_infrastructure",
    "operational_record",
]


def classify_observation(observation: RunObservation) -> str | None:
    """Failure category for a failed run; ``None`` for successes."""
    if observation.status != "failed":
        return None
    if observation.failure_category:
        return observation.failure_category
    return classify_error(
        None, error_type=observation.error_type, message=observation.error or "",
    )


def classify_step(step: StepObservation) -> str | None:
    if step.status != "failed":
        return None
    if step.failure_category:
        return step.failure_category
    return classify_error(None, error_type=step.error_type, message=step.error or "")


def exception_details(error: BaseException) -> dict[str, Any]:
    """Structured failure details from an exception, without leaking keys."""
    category = getattr(error, "failure_category", None) or classify_error(error)
    return {
        "failure_category": category,
        "http_status": getattr(error, "http_status", None)
        or extract_http_status(error),
        "retry_count": int(getattr(error, "retry_count", 0) or 0),
        "provider": str(getattr(error, "provider", "") or ""),
    }


def operational_record(observation: RunObservation) -> dict[str, Any]:
    """One operational-log row for an infrastructure-interrupted attempt."""
    return {
        "attempt_id": observation.attempt_id,
        "run_id": observation.run_id,
        "task_id": observation.task_id or observation.case_id,
        "candidate_id": observation.config_id,
        "provider": observation.provider,
        "model": observation.resolved_model or observation.requested_model,
        "failure_category": observation.failure_category,
        "http_status": observation.http_status,
        "retry_count": observation.retry_count,
        "timestamp": observation.timestamp,
        "recovery_status": observation.recovery_status or "unresolved",
        "duration_ms": observation.duration_ms,
        "cost_usd": observation.cost_usd,
        "cost_status": observation.cost_status,
        "error_type": observation.error_type,
        "scenario_type": observation.scenario_type,
    }
