"""Label design for routing supervision (policy v2).

Label semantics are explicit and never conflate execution with quality:

* ``True``  -- verified success: an explicit (non-structural) evaluation
  passed. Structural substring checks are reported separately as
  ``structural_pass`` and do not imply verified correctness (Phase A).
* ``False`` -- verified failure: evaluation failed, or the run genuinely
  failed during execution (after a valid request was accepted).
* ``None``  -- unknown: success without any quality evaluation, or an
  infrastructure interruption (rate limit, invalid key, quota, outage).
  Infrastructure failures are excluded from dataset rows entirely by the
  pipeline and preserved in the operational log instead.

``duration_ms`` and ``cost_usd`` keep their raw values; missing cost is
``None`` plus a ``cost_status`` of measured/estimated/unavailable/partial.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from typing import Any

from routing.supervision.failures import classify_observation
from routing.supervision.types import RunObservation


LABEL_POLICY_VERSION = "routing-supervision-labels-v2"

_PASS_VALUES = frozenset({"pass", "passed", "success", "succeeded", "verified"})
_FAIL_VALUES = frozenset({"fail", "failed", "failure", "rejected", "error"})
_UNVALIDATED_VALUES = frozenset({"", "pending", "not_run", "not_evaluated", "none"})


@dataclass(frozen=True)
class LabelPolicy:
    """Controls how a raw observation becomes a supervision label.

    ``accept_pending_evaluation_as_success`` defaults to False (v2): a
    response merely being produced is execution success, not verified
    business success, so the validated label stays ``None`` (unknown).
    """

    accept_pending_evaluation_as_success: bool = False
    require_non_empty_response: bool = True
    # Phase A: a structural (substring) pass is NOT verified correctness
    # unless a policy explicitly opts in (legacy behavior).
    structural_counts_as_validated: bool = False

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
    failure_category = classify_observation(observation)
    infrastructure = failure_category is not None and observation.status == "failed" \
        and failure_category in {
            "rate_limit", "quota_exhausted", "invalid_key", "provider_outage",
            "network_failure", "timeout", "model_unavailable",
        }

    response_ok = (
        observation.status == "success"
        and (
            not policy.require_non_empty_response
            or bool((observation.response or "").strip())
        )
    )
    validation_status = normalize_evaluation(observation.evaluation)

    # Phase A semantics: execution, structural checks, and verified
    # correctness are three distinct signals.
    is_structural = getattr(observation, "verification_kind", "") == "structural"
    structural_pass = getattr(observation, "structural_pass", None)
    if structural_pass is None and is_structural and validation_status in {"pass", "fail"}:
        structural_pass = validation_status == "pass"
    explicit_evaluation = validation_status in {"pass", "fail"} and not is_structural
    if infrastructure:
        execution_status = "infrastructure_interrupted"
    elif response_ok:
        execution_status = "success"
    else:
        execution_status = "failed"

    if infrastructure:
        validated_success = None
        validation_basis = "infrastructure_interrupted"
    elif not response_ok:
        validated_success = False
        validation_basis = "execution_failure"
    elif explicit_evaluation and validation_status == "pass":
        validated_success = True
        validation_basis = "evaluation"
    elif explicit_evaluation and validation_status == "fail":
        validated_success = False
        validation_basis = "evaluation"
    elif is_structural and structural_pass is not None:
        if policy.structural_counts_as_validated:
            validated_success = bool(structural_pass)
            validation_basis = "evaluation"
        else:
            validated_success = None
            validation_basis = "structural_only"
    elif policy.accept_pending_evaluation_as_success:
        validated_success = True
        validation_basis = "execution_only"
    else:
        validated_success = None
        validation_basis = "unvalidated"

    cost_status = observation.cost_status or (
        "measured" if observation.cost_usd is not None else "unavailable"
    )
    if observation.cost_usd is None:
        cost_status = "unavailable"

    labels: dict[str, Any] = {
        "validated_success": validated_success,
        # Phase B review: infrastructure-interrupted rows are retained for
        # auditability but must never enter selector training. Unknown
        # (None) labels are likewise excluded by consumers; this flag makes
        # the exclusion explicit in every row.
        "include_in_training": validated_success is not None and not infrastructure,
        "execution_status": execution_status,
        "execution_success": response_ok,
        "structural_pass": structural_pass,
        "verification_kind": getattr(observation, "verification_kind", "") or "",
        "validation_status": validation_status,
        "validation_basis": validation_basis,
        "failure_category": failure_category,
        "infrastructure_failure": infrastructure,
        "duration_ms": observation.duration_ms,
        "duration_known": observation.duration_ms is not None,
        "cost_usd": observation.cost_usd,
        "cost_known": observation.cost_usd is not None,
        "cost_status": cost_status,
        "pricing_source": observation.pricing_source,
        "input_tokens": observation.input_tokens,
        "output_tokens": observation.output_tokens,
        "cached_tokens": observation.cached_tokens,
        "total_tokens": observation.total_tokens,
        "error_type": observation.error_type,
    }
    labels.update(_response_details(observation.response))
    return labels
