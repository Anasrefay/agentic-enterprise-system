"""Learned selector: estimate success and cost per candidate, then rank.

For a request x and each candidate tier c (low / medium / high):

    p(x, c)     calibrated probability of validated success
    cost(x, c)  expected USD cost
    utility     p - lambda_c * (cost / cost_scale)

Only candidates that pass the hard masks are ranked. If the top candidate
has low confidence (low probability or too close to the runner-up), the
selector falls back to the deterministic rule-based router.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Sequence

import numpy as np
from sklearn.base import clone
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from routing.query_only_routing import analyze_text
from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision, select_model
from routing.selector.features_stepwise import StepProgress, live_vector
from routing.selector.hard_masks import (
    TIER_ORDER,
    DefaultHardMaskPolicy,
    HardMaskPolicy,
    MaskContext,
    resolve_choice,
)

CANDIDATES: tuple[str, ...] = TIER_ORDER
ML = "ml_selector"
FALLBACK = "low_confidence_fallback"
BLOCKED = "blocked_all_masked"


class CandidateEstimator:
    """Predicts validated success probability and USD cost for each candidate tier."""

    def __init__(
        self,
        mode: str,
        C: float = 1.0,
        min_cost_rows: int = 8,
        n_calibration_splits: int = 3,
    ):
        self.mode = mode
        self.C = C
        self.min_cost_rows = min_cost_rows
        self.n_calibration_splits = n_calibration_splits

        self.raw_model: Pipeline | None = None
        self.model = None
        self.calibration = "none"
        self.constant_p: float | None = None

        self.cost_models: dict[str, tuple[str, object]] = {}
        self.cost_scale = 0.0
        self.n_train_rows = 0

    def _design(self, X: np.ndarray, configs: Sequence[str]) -> np.ndarray:
        """Append a 3-column one-hot encoding of the candidate tier to X."""
        features = np.asarray(X, dtype=float)
        one_hot_rows: list[list[float]] = []
        for config in configs:
            row = [1.0 if config == candidate else 0.0 for candidate in CANDIDATES]
            one_hot_rows.append(row)
        return np.hstack([features, np.asarray(one_hot_rows, dtype=float)])

    def fit(self, X, configs, groups, success, costs) -> "CandidateEstimator":
        features = np.asarray(X, dtype=float)
        labels = np.asarray(success, dtype=int)
        groups_array = np.asarray(groups)

        self.n_train_rows = len(labels)
        design_matrix = self._design(features, configs)

        if len(set(labels)) < 2:
            # Laplace-smoothed fallback rate if training labels contain only one class.
            self.constant_p = float((labels.sum() + 1) / (len(labels) + 2))
            self.calibration = "none: single class in training data"
        else:
            base_pipeline = Pipeline([
                ("scale", StandardScaler()),
                ("lr", LogisticRegression(C=self.C, max_iter=1000)),
            ])
            self.raw_model = clone(base_pipeline).fit(design_matrix, labels)
            self.model, self.calibration = self._calibrate(
                base_pipeline, design_matrix, labels, groups_array
            )

        self._fit_costs(features, configs, costs)
        return self

    def _calibrate(self, base_pipeline: Pipeline, Z: np.ndarray, y: np.ndarray, groups: np.ndarray):
        n_families = len(set(groups))
        n_splits = min(self.n_calibration_splits, n_families)
        if n_splits < 2:
            return self.raw_model, "none: fewer than 2 families"

        cv_splits = list(GroupKFold(n_splits=n_splits).split(Z, y, groups))
        for train_idx, _ in cv_splits:
            if len(set(y[train_idx])) < 2:
                return self.raw_model, "none: a training fold had a single class"

        calibrated_model = CalibratedClassifierCV(
            base_pipeline, method="sigmoid", cv=cv_splits
        ).fit(Z, y)
        return calibrated_model, f"sigmoid_grouped_cv_{n_splits}_folds"

    def _fit_costs(self, X: np.ndarray, configs: Sequence[str], costs: Sequence[float | None]) -> None:
        configs_array = np.asarray(configs)
        observed_means: list[float] = []

        for candidate in CANDIDATES:
            valid_indices: list[int] = []
            for idx in range(len(configs_array)):
                if configs_array[idx] == candidate and costs[idx] is not None:
                    valid_indices.append(idx)

            known_costs = np.array([costs[idx] for idx in valid_indices], dtype=float)

            if len(valid_indices) >= self.min_cost_rows:
                ridge_pipe = Pipeline([
                    ("scale", StandardScaler()),
                    ("ridge", Ridge(alpha=1.0)),
                ])
                ridge_pipe.fit(X[valid_indices], known_costs)
                self.cost_models[candidate] = ("ridge", ridge_pipe)
            else:
                mean_cost = float(known_costs.mean()) if len(valid_indices) > 0 else 0.0
                self.cost_models[candidate] = ("mean", mean_cost)

            if len(valid_indices) > 0:
                observed_means.append(float(known_costs.mean()))

        self.cost_scale = max(observed_means, default=0.0)

    def predict_p(self, X, configs: Sequence[str], calibrated: bool = True) -> np.ndarray:
        features = np.asarray(X, dtype=float)
        if self.constant_p is not None:
            return np.full(len(features), self.constant_p)

        active_model = self.model if calibrated else self.raw_model
        design_matrix = self._design(features, configs)
        return active_model.predict_proba(design_matrix)[:, 1]

    def predict_cost(self, x, config: str) -> float:
        kind, model_or_value = self.cost_models[config]
        if kind == "mean":
            return max(0.0, float(model_or_value))

        single_row = np.asarray(x, dtype=float).reshape(1, -1)
        predicted = float(model_or_value.predict(single_row)[0])
        return max(0.0, predicted)

    def normalized_cost(self, cost: float) -> float:
        if self.cost_scale <= 0:
            return 0.0
        return cost / self.cost_scale


@dataclass
class Choice:
    """Full audit record for a single routing selection."""

    config_id: str | None
    reason_code: str
    probs: dict[str, float] = field(default_factory=dict)
    costs: dict[str, float] = field(default_factory=dict)
    utilities: dict[str, float] = field(default_factory=dict)
    masked: dict[str, str] = field(default_factory=dict)
    margin: float | None = None


class Selector:
    """Applies hard masks -> ranks feasible options by utility -> falls back on low confidence."""

    def __init__(
        self,
        estimator: CandidateEstimator,
        lambda_c: float = 0.0,
        tau_prob: float = 0.0,
        tau_margin: float = 0.0,
        mask_policy: HardMaskPolicy | None = None,
    ):
        self.estimator = estimator
        self.lambda_c = lambda_c
        self.tau_prob = tau_prob
        self.tau_margin = tau_margin
        self.mask_policy = mask_policy or DefaultHardMaskPolicy()

    @property
    def mode(self) -> str:
        return self.estimator.mode

    def choose(self, x, context: MaskContext, rule_category: str, rule_risk: str) -> Choice:
        # 1. Estimate calibrated success probability and cost for every candidate.
        probs: dict[str, float] = {}
        costs: dict[str, float] = {}
        for candidate in CANDIDATES:
            probs[candidate] = float(self.estimator.predict_p([x], [candidate])[0])
            costs[candidate] = self.estimator.predict_cost(x, candidate)

        # 2. Enforce hard masks BEFORE ranking.
        mask_result = self.mask_policy.apply(context, CANDIDATES, costs)
        if not mask_result.feasible:
            return Choice(
                config_id=None,
                reason_code=BLOCKED,
                probs=probs,
                costs=costs,
                masked=dict(mask_result.masked),
            )

        # 3. Compute utility for feasible candidates and rank highest-first (cheaper tier breaks ties).
        utilities: dict[str, float] = {}
        for candidate in mask_result.feasible:
            norm_cost = self.estimator.normalized_cost(costs[candidate])
            utilities[candidate] = probs[candidate] - (self.lambda_c * norm_cost)

        ranked = sorted(
            mask_result.feasible,
            key=lambda c: (-utilities[c], TIER_ORDER.index(c)),
        )

        best_candidate = ranked[0]
        if len(ranked) > 1:
            margin = abs(probs[best_candidate] - probs[ranked[1]])
        else:
            margin = None

        # 4. Check confidence thresholds; delegate to rule-based fallback if uncertain.
        low_prob = probs[best_candidate] < self.tau_prob
        low_margin = margin is not None and margin < self.tau_margin

        if not low_prob and not low_margin:
            return Choice(
                config_id=best_candidate,
                reason_code=ML,
                probs=probs,
                costs=costs,
                utilities=utilities,
                masked=dict(mask_result.masked),
                margin=margin,
            )

        rule_preferred = select_model(rule_category, rule_risk)
        fallback_candidate = resolve_choice(rule_preferred, mask_result.feasible)
        return Choice(
            config_id=fallback_candidate,
            reason_code=FALLBACK if fallback_candidate else BLOCKED,
            probs=probs,
            costs=costs,
            utilities=utilities,
            masked=dict(mask_result.masked),
            margin=margin,
        )

    def predict_route(
        self,
        task_id: str,
        text: str,
        step: StepProgress | None = None,
        remaining_budget_usd: float | None = None,
        allowed_models: tuple[str, ...] | None = None,
    ) -> RouteDecision:
        """Route a raw user request and return a standard RouteDecision."""
        analysis = analyze_text(text)
        context = MaskContext(
            risk_level=analysis.risk_level,
            intent=analysis.intent,
            remaining_budget_usd=remaining_budget_usd,
            allowed_models=allowed_models,
        )
        feature_vec = live_vector(text, self.mode, step)
        choice = self.choose(feature_vec, context, analysis.category, analysis.risk_level)

        # Base rule decision supplies verification and human-approval policy flags.
        base_decision = make_route_decision(task_id, analysis.category, analysis.risk_level)
        probs_summary = ", ".join(f"{c}={p:.2f}" for c, p in choice.probs.items())
        masked_summary = ", ".join(f"{c}:{r}" for c, r in choice.masked.items()) or "none"
        explanation = (
            f"{choice.reason_code}: chose {choice.config_id} "
            f"(p_success {probs_summary}; masked {masked_summary})."
        )

        return replace(
            base_decision,
            selected_model=choice.config_id,
            requires_human_approval=base_decision.requires_human_approval or choice.config_id is None,
            reason=explanation,
            policy_version=f"selector-{self.mode}-1.0",
            reason_code=choice.reason_code,
        )