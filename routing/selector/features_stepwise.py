"""Feature vectors for the two selector modes.

query_only  the 35 decision-time query features (from routing/supervision).
stepwise    the same 35 + 6 workflow-progress features.

Leakage rule: every step feature is computed from what happened BEFORE the
current node runs. The current node's own status/result is never used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from orchestration.contracts.step_result import StepStatus
from orchestration.contracts.task_state import NodeStatus, TaskState
from routing.query_only_routing import analyze_text
from routing.supervision.features import (
    UNKNOWN_CATEGORY,
    extract_state_features,
    feature_vector,
)
from routing.supervision.types import TrainingCase

MODES = ("query_only", "stepwise")

STEP_FEATURE_NAMES: tuple[str, ...] = (
    "step_index",
    "verified_milestones_ratio",
    "dependency_count",
    "missing_fields_count",
    "remaining_budget_ratio",
    "recent_verification_failures",
)
RECENT_WINDOW = 3  # Only look at the latest 3 finished steps for recent failures.


@dataclass(frozen=True)
class StepProgress:
    """Workflow progress known before a node is routed."""

    step_index: float = 0.0
    verified_milestones_ratio: float = 0.0
    dependency_count: float = 0.0
    missing_fields_count: float = 0.0
    remaining_budget_ratio: float = 1.0
    recent_verification_failures: float = 0.0

    @classmethod
    def initial(cls) -> "StepProgress":
        """Fresh single-shot request where no prior steps have run yet."""
        return cls()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StepProgress":
        """Build a StepProgress object safely from a dictionary."""
        parsed: dict[str, float] = {}
        for name in STEP_FEATURE_NAMES:
            if name in data and data[name] is not None:
                parsed[name] = float(data[name])
        return cls(**parsed)

    def to_vector(self) -> list[float]:
        """Convert the 6 fields into a plain list of floats in fixed order."""
        return [
            float(self.step_index),
            float(self.verified_milestones_ratio),
            float(self.dependency_count),
            float(self.missing_fields_count),
            float(self.remaining_budget_ratio),
            float(self.recent_verification_failures),
        ]


def derive_step_progress(state: TaskState, node_id: str) -> StepProgress:
    """Compute the 6 step features from TaskState for node_id."""
    current_node = state.nodes[node_id]

    # 1. Count completed steps and verified (successful) steps BEFORE current node.
    completed_count = 0
    verified_count = 0
    for nid in state.nodes:
        if nid == node_id:
            # Never look at the current node itself (prevents data leakage).
            continue
        if state.node_status.get(nid) == NodeStatus.COMPLETED:
            completed_count += 1
            result = state.results.get(nid)
            if result is not None and result.status == StepStatus.SUCCESS:
                verified_count += 1

    total_nodes = len(state.nodes)
    if total_nodes > 0:
        verified_ratio = verified_count / total_nodes
    else:
        verified_ratio = 0.0

    # 2. Count required input fields that are still missing from request.context.
    required_fields = current_node.params.get("required_fields", [])
    missing_count = 0
    for field_name in required_fields:
        if field_name not in state.request.context:
            missing_count += 1

    # 3. Compute remaining budget ratio (defaults to 1.0 when no budget is set).
    total_budget = state.request.context.get("budget_total_usd")
    spent_budget = state.request.context.get("budget_spent_usd", 0.0)
    if total_budget:
        raw_ratio = 1.0 - (float(spent_budget) / float(total_budget))
        remaining_ratio = min(1.0, max(0.0, raw_ratio))
    else:
        remaining_ratio = 1.0

    # 4. Count failures among the last RECENT_WINDOW finished steps (excluding current node).
    past_results = []
    for nid, result in state.results.items():
        if nid != node_id:
            past_results.append(result)

    past_results.sort(key=lambda r: r.finished_at)
    recent_results = past_results[-RECENT_WINDOW:]

    recent_failures = 0
    for result in recent_results:
        if result.status != StepStatus.SUCCESS:
            recent_failures += 1

    return StepProgress(
        step_index=float(completed_count),
        verified_milestones_ratio=verified_ratio,
        dependency_count=float(len(current_node.depends_on)),
        missing_fields_count=float(missing_count),
        remaining_budget_ratio=remaining_ratio,
        recent_verification_failures=float(recent_failures),
    )


def _check_mode(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"Unknown feature mode '{mode}'. Use one of {MODES}.")


def feature_names_for(mode: str, query_names: tuple[str, ...]) -> tuple[str, ...]:
    """Return the exact ordered tuple of feature names for the selected mode."""
    _check_mode(mode)
    if mode == "stepwise":
        return query_names + STEP_FEATURE_NAMES
    return query_names


def row_vector(row: Mapping[str, Any], mode: str) -> list[float]:
    """Build the feature vector for one dataset row (used in train/val/test).

    Dataset v2 rows are single-shot cases, so they have no workflow state andget StepProgress.initial(). A later multi-step dataset can include astep_progress dict per row and it will be picked up automatically.
    """
    _check_mode(mode)
    vector = [float(value) for value in row["feature_vector"]]
    if mode == "stepwise":
        raw_progress = row.get("step_progress") or {}
        progress = StepProgress.from_dict(raw_progress)
        vector.extend(progress.to_vector())
    return vector


def live_vector(text: str, mode: str, step: StepProgress | None = None) -> list[float]:
    """Build the feature vector for a live user request (raw text only).

    Users do not label their own category or difficulty at runtime, so we infer
    the category from text and place difficulty in the ``__other__`` bucket.
    """
    _check_mode(mode)
    analysis = analyze_text(text)

    # Wrap the live text in a TrainingCase so we reuse the exact same 35-feature encoder.
    live_case = TrainingCase(
        case_id="live",
        family="live",
        text=text,
        category=analysis.category,
        difficulty="medium",
    )
    features = extract_state_features(live_case)
    features["difficulty"] = UNKNOWN_CATEGORY

    vector = feature_vector(features)
    if mode == "stepwise":
        current_step = step if step is not None else StepProgress.initial()
        vector.extend(current_step.to_vector())
    return vector