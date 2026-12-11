"""Label design for routing supervision.

A run contributes three things to supervision:

1. ``validated_success`` - the response was produced and is not known to have
   failed validation. When an explicit evaluation result exists it wins; when
   it is still ``pending``/``not_run`` the label falls back to execution
   validation and records that basis instead of pretending a quality judgement
   happened.
2. ``duration_ms`` - measured wall-clock duration for successes *and* failures.
3. ``cost_usd`` - reported provider cost, kept as ``None`` plus ``cost_known``
   when the provider did not report a value.

Failed runs are never dropped. That is what makes the dataset usable for a
cost-aware router: a configuration that fails is a real option with an
observable downside, not a missing row.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from typing import Any

from routing.supervision.types import RunObservation


LABEL_POLICY_VERSION = "routing-supervision-labels-v1"

_PASS_VALUES = frozenset({"pass", "passed", "success", "succeeded", "verified"})
_FAIL_VALUES = frozenset({"fail", "failed", "failure", "rejected", "error"})
_UNVALIDATED_VALUES = frozenset({"", "pending", "not_run", "not_evaluated", "none"})


@dataclass(frozen=True)
class LabelPolicy:
    """Controls how a raw observation becomes a supervision label."""

    accept_pending_evaluation_as_success: bool = True
    require_non_empty_response: bool = True

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["policy_version"] = LABEL_POLICY_VERSION
        return data


DEFAULT_LABEL_POLICY = LabelPolicy()


def normalize_evaluation(value: str | None) -> str:
    """Return one of ``pass``, ``fail``, ``pending`` or ``not_evaluated``."""
    normalized = (value or "").strip().lower()
    if normalized in _PASS_VALUES:
        return "pass"
    if normalized in _FAIL_VALUES:
        return "fail"
    if normalized in _UNVALIDATED_VALUES:
        return (
            "pending"
            if normalized == "pending"
            else "not_evaluated"
        )
    return "pending"


def _response_details(response: str | None) -> dict[str, Any]:
    if response is None:
        return {"response_chars": None, "response_sha256": None}
    return {
        "response_chars": len(response),
        "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest(),
    }


def build_labels(
    observation: RunObservation,
    policy: LabelPolicy = DEFAULT_LABEL_POLICY,
) -> dict[str, Any]:
    """Build validated success, cost and duration labels for one run."""
    response_ok = (
        observation.status == "success"
        and (
            not policy.require_non_empty_response
            or bool((observation.response or "").strip())
        )
    )
    validation_status = normalize_evaluation(observation.evaluation)

    if not response_ok:
        validated_success = False
        validation_basis = "execution_failure"
    elif validation_status == "pass":
        validated_success = True
        validation_basis = "evaluation"
    elif validation_status == "fail":
        validated_success = False
        validation_basis = "evaluation"
    elif policy.accept_pending_evaluation_as_success:
        validated_success = True
        validation_basis = "execution_only"
    else:
        validated_success = False
        validation_basis = "unvalidated"

    labels: dict[str, Any] = {
        "validated_success": validated_success,
        "execution_success": response_ok,
        "validation_status": validation_status,
        "validation_basis": validation_basis,
        "duration_ms": observation.duration_ms,
        "duration_known": observation.duration_ms is not None,
        "cost_usd": observation.cost_usd,
        "cost_known": observation.cost_usd is not None,
        "input_tokens": observation.input_tokens,
        "output_tokens": observation.output_tokens,
        "total_tokens": observation.total_tokens,
        "error_type": observation.error_type,
    }
    labels.update(_response_details(observation.response))
    return labels
