"""Fast tests for the M2 learned selector (W9-12)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from orchestration.contracts.plan_node import PlanNode
from orchestration.contracts.request import Request
from orchestration.contracts.step_result import StepResult
from orchestration.contracts.task_state import NodeStatus, TaskState
from routing.route_decision import RouteDecision
from routing.selector.features_stepwise import (
    STEP_FEATURE_NAMES,
    derive_step_progress,
    live_vector,
    row_vector,
)
from routing.selector.freeze import MANIFEST_FILE, load_frozen_selector
from routing.selector.hard_masks import DefaultHardMaskPolicy, MaskContext
from routing.selector.model import (
    BLOCKED,
    FALLBACK,
    ML,
    CandidateEstimator,
    Selector,
)
from routing.supervision.dataset import load_dataset_view

DATASET = Path("experiments/supervision/datasets/routing-supervision-v2")
LOW_RISK = MaskContext(risk_level="low", intent="read")

EXPECTED_ARTIFACTS = (
    "frozen_selector.joblib",
    "frozen_manifest.json",
    "calibration_query_only.png",
    "calibration_stepwise.png",
    "validation_results.json",
    "validation_summary.md",
    "cost_ledger.json",
    "cost_ledger.md",
)


class FakeEstimator:
    """Returns fixed probabilities so ranking and fallback are easy to test."""

    mode = "query_only"
    cost_scale = 0.0

    def __init__(self, probs: dict[str, float]):
        self.probs = probs

    def predict_p(self, X, configs, calibrated: bool = True) -> np.ndarray:
        return np.array([self.probs[c] for c in configs])

    def predict_cost(self, x, config: str) -> float:
        return 0.0

    def normalized_cost(self, cost: float) -> float:
        return 0.0


# ---- 1. Hard masks (M5) -----------------------------------------------------
def test_masks_block_low_tier_for_risky_actions():
    policy = DefaultHardMaskPolicy()
    result = policy.apply(MaskContext("critical", "write"), ("low", "medium", "high"), {})
    assert result.feasible == ("medium", "high")
    assert "low" in result.masked


def test_masks_block_over_budget_and_disallowed_models():
    policy = DefaultHardMaskPolicy()
    costs = {"low": 0.01, "medium": 0.5, "high": 2.0}

    over = policy.apply(
        MaskContext("low", remaining_budget_usd=0.1),
        ("low", "medium", "high"),
        costs,
    )
    assert over.feasible == ("low",)
    assert over.masked["high"] == "over_budget"

    allowed = policy.apply(
        MaskContext("low", allowed_models=("medium",)),
        ("low", "medium", "high"),
        costs,
    )
    assert allowed.feasible == ("medium",)


def test_all_masked_is_blocked_and_never_ranked():
    selector = Selector(FakeEstimator({"low": 0.9, "medium": 0.9, "high": 0.9}))
    choice = selector.choose([0.0], MaskContext("low", allowed_models=()), "query", "low")
    assert choice.config_id is None
    assert choice.reason_code == BLOCKED


def test_masked_candidate_is_never_chosen_even_if_best():
    selector = Selector(FakeEstimator({"low": 0.99, "medium": 0.6, "high": 0.5}))
    choice = selector.choose([0.0], MaskContext("high", "write"), "query", "high")
    assert choice.config_id == "medium"
    assert "low" in choice.masked


# ---- 2. Cost estimator with unknown costs -----------------------------------
def test_cost_estimator_ignores_unknown_costs():
    rng = np.random.default_rng(0)
    n_rows = 36
    X = rng.normal(size=(n_rows, 4))
    configs = ["low", "medium", "high"] * 12
    families = [f"f{i % 6}" for i in range(n_rows)]
    success = [i % 2 == 0 for i in range(n_rows)]
    costs = [0.01 if c == "low" else None for c in configs]  # medium/high never known

    est = CandidateEstimator("query_only").fit(X, configs, families, success, costs)
    assert est.predict_cost(X[0], "low") >= 0.0
    assert est.predict_cost(X[0], "medium") == 0.0  # no known rows -> 0.0
    assert est.normalized_cost(0.01) >= 0.0


def test_estimator_handles_single_class_training_data():
    X = np.zeros((6, 3))
    configs = ["low", "medium", "high"] * 2
    families = ["a", "a", "b", "b", "c", "c"]
    success = [True] * 6
    costs = [None] * 6

    est = CandidateEstimator("query_only").fit(X, configs, families, success, costs)
    probs = est.predict_p(X, ["low"] * 6)
    assert 0.0 < probs[0] < 1.0


# ---- 3. Low-confidence fallback ---------------------------------------------
def test_low_probability_triggers_rule_fallback():
    # Best p is 0.55 < tau_prob 0.7 -> fall back to rules ("medium" for medium risk).
    selector = Selector(FakeEstimator({"low": 0.55, "medium": 0.3, "high": 0.2}), tau_prob=0.7)
    choice = selector.choose([0.0], LOW_RISK, "business_research", "medium")
    assert choice.reason_code == FALLBACK
    assert choice.config_id == "medium"


def test_close_margin_triggers_fallback_and_confident_case_does_not():
    close = Selector(FakeEstimator({"low": 0.80, "medium": 0.78, "high": 0.1}), tau_margin=0.05)
    assert close.choose([0.0], LOW_RISK, "query", "low").reason_code == FALLBACK

    sure = Selector(
        FakeEstimator({"low": 0.90, "medium": 0.5, "high": 0.1}),
        tau_prob=0.7,
        tau_margin=0.05,
    )
    choice = sure.choose([0.0], LOW_RISK, "query", "low")
    assert choice.reason_code == ML
    assert choice.config_id == "low"


def test_fallback_choice_is_also_masked():
    # Rule prefers "low", but low is masked (risky) -> escalate to next allowed tier ("medium").
    selector = Selector(FakeEstimator({"low": 0.4, "medium": 0.4, "high": 0.4}), tau_prob=0.9)
    choice = selector.choose([0.0], MaskContext("critical", "write"), "query", "low")
    assert choice.reason_code == FALLBACK
    assert choice.config_id == "medium"


# ---- 4. Step-wise features: no leakage --------------------------------------
def _make_node(node_id: str, depends_on: tuple[str, ...] = (), **kwargs) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        role="ops",
        instruction="do",
        depends_on=depends_on,
        output_schema={},
        side_effect_class="read",
        **kwargs,
    )


def _state() -> TaskState:
    state = TaskState.new(Request(goal="refund", context={"order_id": "1"}))
    state.nodes["a"] = _make_node("a")
    state.nodes["b"] = _make_node("b", ("a",), params={"required_fields": ["order_id", "amount"]})
    state.node_status["a"] = NodeStatus.COMPLETED
    state.node_status["b"] = NodeStatus.RUNNING
    state.results["a"] = StepResult.ok("a")
    return state


def test_step_features_use_only_past_information():
    state = _state()
    before = derive_step_progress(state, "b")
    assert before.step_index == 1
    assert before.dependency_count == 1
    assert before.missing_fields_count == 1  # "amount" is missing
    assert before.verified_milestones_ratio == 0.5

    # The current node's own outcome must NOT change its features.
    state.results["b"] = StepResult.failed("b", reason="boom")
    state.node_status["b"] = NodeStatus.FAILED
    assert derive_step_progress(state, "b") == before


def test_feature_vector_lengths_and_live_matches_dataset():
    view = load_dataset_view(DATASET, "train")
    query_vec = row_vector(view.rows[0], "query_only")
    stepwise_vec = row_vector(view.rows[0], "stepwise")

    assert len(query_vec) == 35
    assert len(stepwise_vec) == 35 + len(STEP_FEATURE_NAMES)
    assert len(live_vector("What is our refund policy?", "stepwise")) == len(stepwise_vec)


# ---- 5. End-to-end train -> freeze -> reload -> predict ---------------------
@pytest.mark.skipif(not DATASET.exists(), reason="v2 dataset not on disk")
def test_train_freeze_reload_predict(tmp_path: Path):
    from experiments.train_selector import main

    exit_code = main(["--dataset", str(DATASET), "--output-dir", str(tmp_path)])
    assert exit_code == 0

    for artifact_name in EXPECTED_ARTIFACTS:
        assert (tmp_path / artifact_name).exists(), artifact_name
    assert not (tmp_path / "test_results.json").exists()  # test split stays sealed

    selector = load_frozen_selector(tmp_path)
    decision = selector.predict_route("t1", "What is the status of order 42?")
    assert isinstance(decision, RouteDecision)
    assert decision.selected_model in ("low", "medium", "high")
    assert decision.reason_code in (ML, FALLBACK)

    risky = selector.predict_route("t2", "Refund the customer $500 for invoice 7.")
    assert risky.selected_model != "low"
    assert risky.requires_human_approval

    manifest_path = tmp_path / MANIFEST_FILE
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError):
        load_frozen_selector(tmp_path)