"""Tuning, validation comparison, calibration plots, and cost ledger generation.

Evaluation runs as an offline replay: every (case, candidate) pair was already
executed in W6-8, so for any policy's selected tier we look up its real outcome.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision, select_model
from routing.selector.features_stepwise import row_vector
from routing.selector.hard_masks import (
    DefaultHardMaskPolicy,
    MaskContext,
    resolve_choice,
)
from routing.selector.model import (
    BLOCKED,
    CANDIDATES,
    FALLBACK,
    CandidateEstimator,
    Selector,
)
from routing.supervision.dataset import DatasetView

# Same difficulty -> risk mapping used by the existing benchmark
# (experiments/run_routing_benchmark.py).
DIFFICULTY_TO_RISK = {"easy": "low", "medium": "medium", "hard": "high"}

LAMBDA_GRID = (0.0, 0.1, 0.25, 0.5, 1.0)
# Non-zero floors ensure the low-confidence fallback policy remains active at serving time.
TAU_PROB_GRID = (0.5, 0.6, 0.7, 0.8, 0.9)
TAU_MARGIN_GRID = (0.02, 0.05, 0.1, 0.2)
N_BINS = 5


# ------------------------------------------------------------------ Cases ----
@dataclass(frozen=True)
class Case:
    """All candidate outcomes and decision-time features for one evaluation case."""

    case_id: str
    family: str
    features: dict[str, Any]
    vector: list[float]
    outcomes: dict[str, tuple[bool, float | None]]  # candidate -> (validated_success, cost_usd)

    @property
    def context(self) -> MaskContext:
        return MaskContext(
            risk_level=self.features["inferred_risk"],
            intent=self.features["inferred_intent"],
        )


def build_cases(view: DatasetView, mode: str) -> list[Case]:
    """Group per-(case, candidate) dataset rows into one Case object per case."""
    grouped: dict[str, dict[str, Any]] = {}
    for row, is_success, cost in zip(view.rows, view.validated_success, view.cost_usd):
        if is_success is None:
            continue  # unknown label: never replayed as success or failure
        case_id = row["case_id"]
        if case_id not in grouped:
            grouped[case_id] = {"row": row, "outcomes": {}}
        grouped[case_id]["outcomes"][row["config_id"]] = (is_success, cost)

    cases: list[Case] = []
    for case_id, entry in grouped.items():
        has_all_candidates = all(candidate in entry["outcomes"] for candidate in CANDIDATES)
        if not has_all_candidates:
            continue
        sample_row = entry["row"]
        cases.append(
            Case(
                case_id=case_id,
                family=sample_row["family"],
                features=sample_row["features"],
                vector=row_vector(sample_row, mode),
                outcomes=entry["outcomes"],
            )
        )
    return cases


def train_matrices(view: DatasetView, mode: str):
    """Extract feature matrix X and parallel target/group lists for CandidateEstimator.fit.

    Rows with unknown (``None``) validated labels are excluded: they carry
    no supervision signal and must not be treated as failures.
    """
    X: list[list[float]] = []
    configs: list[str] = []
    families: list[str] = []
    success: list[bool] = []
    costs: list[float | None] = []
    for row, label, cost in zip(
        view.rows, view.validated_success, view.cost_usd
    ):
        if label is None:
            continue
        X.append(row_vector(row, mode))
        configs.append(row["config_id"])
        families.append(row["family"])
        success.append(bool(label))
        costs.append(cost)
    return (X, configs, families, success, costs)


# --------------------------------------------------------------- Policies ----
Chooser = Callable[[Case], tuple[str | None, str]]  # returns (selected_config, reason_code)


def _apply_masks_to_rule(preferred_model: str, case: Case) -> tuple[str | None, str]:
    mask_result = DefaultHardMaskPolicy().apply(case.context, CANDIDATES, {})
    allowed_choice = resolve_choice(preferred_model, mask_result.feasible)
    if allowed_choice is None:
        return None, BLOCKED
    return allowed_choice, "rule"


def rule_based_chooser(case: Case) -> tuple[str | None, str]:
    risk = DIFFICULTY_TO_RISK[case.features["difficulty"]]
    decision = make_route_decision(case.case_id, case.features["category"], risk)
    return _apply_masks_to_rule(decision.selected_model, case)


def query_only_heuristic_chooser(case: Case) -> tuple[str | None, str]:
    preferred = select_model(
        case.features["inferred_category"],
        case.features["inferred_risk"],
    )
    return _apply_masks_to_rule(preferred, case)


def selector_chooser(selector: Selector) -> Chooser:
    def choose(case: Case) -> tuple[str | None, str]:
        choice = selector.choose(
            case.vector,
            case.context,
            case.features["inferred_category"],
            case.features["inferred_risk"],
        )
        return choice.config_id, choice.reason_code

    return choose


# ---------------------------------------------------------------- Metrics ----
def replay(cases: list[Case], chooser: Chooser) -> dict[str, Any]:
    """Replay a routing policy on cases and compute success rate, cost, and action rates."""
    successes: list[bool] = []
    known_costs: list[float] = []
    reason_counts: Counter[str] = Counter()
    choice_counts: Counter[str] = Counter()

    for case in cases:
        chosen_config, reason_code = chooser(case)
        reason_counts[reason_code] += 1
        choice_counts[str(chosen_config)] += 1

        if chosen_config is None:
            # A blocked request did not complete the task.
            successes.append(False)
            continue

        is_success, cost = case.outcomes[chosen_config]
        successes.append(is_success)
        if cost is not None:
            known_costs.append(cost)

    total_cases = max(len(cases), 1)
    return {
        "n_cases": len(cases),
        "success_rate": sum(successes) / total_cases,
        "expected_cost_usd": float(np.mean(known_costs)) if known_costs else 0.0,
        "n_cost_known": len(known_costs),
        "fallback_rate": reason_counts[FALLBACK] / total_cases,
        "blocked_rate": reason_counts[BLOCKED] / total_cases,
        "choices": dict(choice_counts),
    }


def brier(predicted_probs: np.ndarray, actual_outcomes: np.ndarray) -> float:
    """Mean squared error between predicted probabilities and binary outcomes."""
    return float(np.mean((predicted_probs - actual_outcomes) ** 2))


def reliability(predicted_probs: np.ndarray, actual_outcomes: np.ndarray, bins: int = N_BINS):
    """Compute reliability curve points (mean_pred, observed_rate, count) and ECE."""
    bin_edges = np.linspace(0.0, 1.0, bins + 1)
    bin_indices = np.clip(np.digitize(predicted_probs, bin_edges[1:-1]), 0, bins - 1)

    curve_points: list[tuple[float, float, int]] = []
    ece = 0.0
    for bin_idx in range(bins):
        in_bin = bin_indices == bin_idx
        if not in_bin.any():
            continue

        mean_pred = float(predicted_probs[in_bin].mean())
        observed_rate = float(actual_outcomes[in_bin].mean())
        count = int(in_bin.sum())
        bin_weight = float(in_bin.mean())

        curve_points.append((mean_pred, observed_rate, count))
        ece += bin_weight * abs(mean_pred - observed_rate)

    return curve_points, float(ece)


def probability_metrics(est: CandidateEstimator, view: DatasetView, mode: str) -> dict[str, Any]:
    X, configs, _, success, _ = train_matrices(view, mode)
    y_true = np.asarray(success, dtype=float)

    metrics: dict[str, Any] = {}
    for label, use_calibrated in (("calibrated", True), ("uncalibrated", False)):
        probs = est.predict_p(X, configs, calibrated=use_calibrated)
        points, ece = reliability(probs, y_true)
        metrics[label] = {
            "brier": brier(probs, y_true),
            "ece": ece,
            "points": points,
        }
    return metrics


def mask_rate(cases: list[Case]) -> float:
    """Fraction of (case, candidate) pairs removed by M5 hard masks."""
    policy = DefaultHardMaskPolicy()
    total_masked = 0
    for case in cases:
        mask_result = policy.apply(case.context, CANDIDATES, {})
        total_masked += len(mask_result.masked)

    total_pairs = max(len(cases) * len(CANDIDATES), 1)
    return total_masked / total_pairs


# ----------------------------------------------------------------- Tuning ----
def _mean_validation_utility(estimator: CandidateEstimator, lambda_c: float, cases: list[Case]) -> float:
    selector = Selector(estimator, lambda_c=lambda_c)
    choose = selector_chooser(selector)
    total_utility = 0.0

    for case in cases:
        chosen_config, _ = choose(case)
        if chosen_config is None:
            is_success, cost = False, None
        else:
            is_success, cost = case.outcomes[chosen_config]
        total_utility += float(is_success) - lambda_c * estimator.normalized_cost(cost or 0.0)

    return total_utility / max(len(cases), 1)


def tune(est: CandidateEstimator, cases: list[Case]) -> dict[str, Any]:
    """Tune lambda_c, tau_prob, and tau_margin on the validation split ONLY."""
    # 1. Pick lambda_c that maximizes validation utility (smaller lambda breaks ties).
    best_lambda = LAMBDA_GRID[0]
    best_lambda_score: tuple[float, float] | None = None
    for lam in LAMBDA_GRID:
        utility = _mean_validation_utility(est, lam, cases)
        score = (utility, -lam)
        if best_lambda_score is None or score > best_lambda_score:
            best_lambda_score = score
            best_lambda = lam

    # 2. Pick (tau_prob, tau_margin) that maximizes success rate (lower fallback/thresholds break ties).
    best_tau_prob = TAU_PROB_GRID[0]
    best_tau_margin = TAU_MARGIN_GRID[0]
    best_threshold_score: tuple[float, float, float, float] | None = None

    for tau_prob in TAU_PROB_GRID:
        for tau_margin in TAU_MARGIN_GRID:
            candidate_selector = Selector(
                est,
                lambda_c=best_lambda,
                tau_prob=tau_prob,
                tau_margin=tau_margin,
            )
            stats = replay(cases, selector_chooser(candidate_selector))
            score = (
                stats["success_rate"],
                -stats["fallback_rate"],
                -tau_prob,
                -tau_margin,
            )
            if best_threshold_score is None or score > best_threshold_score:
                best_threshold_score = score
                best_tau_prob = tau_prob
                best_tau_margin = tau_margin

    return {
        "lambda_c": best_lambda,
        "tau_prob": best_tau_prob,
        "tau_margin": best_tau_margin,
        "lambda_is_degenerate": est.cost_scale == 0.0,
    }


# ------------------------------------------------------------------ Plots ----
def plot_calibration(metrics: dict[str, Any], mode: str, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(5.2, 5.2))
    ax.plot([0, 1], [0, 1], "k--", lw=1, label="perfect")

    for label, color in (("uncalibrated", "tab:orange"), ("calibrated", "tab:blue")):
        series = metrics[label]
        if not series["points"]:
            continue
        pred_means, obs_rates, bin_counts = zip(*series["points"])
        ax.plot(
            pred_means,
            obs_rates,
            "o-",
            color=color,
            label=f"{label} (Brier {series['brier']:.3f}, ECE {series['ece']:.3f})",
        )
        for x_val, y_val, count in zip(pred_means, obs_rates, bin_counts):
            ax.annotate(
                f"n={count}",
                (x_val, y_val),
                textcoords="offset points",
                xytext=(4, -10),
                fontsize=7,
            )

    ax.set(
        xlabel="predicted P(success)",
        ylabel="observed success rate",
        xlim=(0, 1),
        ylim=(0, 1.05),
        title=f"Reliability - {mode} (validation)",
    )
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


# ------------------------------------------------------------ Comparison ----
def compare_on_split(val_view: DatasetView, selectors: dict[str, Selector]) -> dict[str, Any]:
    """Compare rule_based, query_only_heuristic, query_only_ml, and stepwise_ml."""
    policies: dict[str, Any] = {}
    base_cases = build_cases(val_view, "query_only")

    policies["rule_based"] = replay(base_cases, rule_based_chooser)
    policies["query_only_heuristic"] = replay(base_cases, query_only_heuristic_chooser)

    for mode, selector in selectors.items():
        mode_cases = build_cases(val_view, mode)
        stats = replay(mode_cases, selector_chooser(selector))
        prob_stats = probability_metrics(selector.estimator, val_view, mode)
        stats["brier"] = prob_stats["calibrated"]["brier"]
        stats["ece"] = prob_stats["calibrated"]["ece"]
        stats["brier_uncalibrated"] = prob_stats["uncalibrated"]["brier"]
        stats["ece_uncalibrated"] = prob_stats["uncalibrated"]["ece"]
        policies[f"{mode}_ml"] = stats

    shared_mask_rate = mask_rate(base_cases)
    for policy_stats in policies.values():
        policy_stats["mask_rate"] = shared_mask_rate

    return {
        "n_cases": len(base_cases),
        "n_rows": len(val_view),
        "mask_rate": shared_mask_rate,
        "policies": policies,
    }


def write_validation_summary(
    results: dict[str, Any],
    tuned: dict[str, Any],
    path: Path,
    split: str = "validation",
) -> None:
    def fmt(value: float | None, spec: str = ".3f") -> str:
        return "n/a" if value is None else format(value, spec)

    lines = [
        f"# Selector comparison - {split} split",
        "",
        f"{results['n_cases']} cases ({results['n_rows']} case x candidate rows). "
        "Success/cost are an offline replay of the real W6-8 runs.",
        "",
        "| Policy | Success rate | Expected cost (USD) | Brier | ECE | Fallback rate | Mask rate |",
        "|---|---|---|---|---|---|---|",
    ]

    for policy_name, stats in results["policies"].items():
        lines.append(
            f"| {policy_name} | {fmt(stats['success_rate'])} | {fmt(stats['expected_cost_usd'], '.4f')} | "
            f"{fmt(stats.get('brier'))} | {fmt(stats.get('ece'))} | "
            f"{fmt(stats['fallback_rate'])} | {fmt(stats['mask_rate'])} |"
        )

    lines.extend([
        "",
        "## Tuned on validation",
        "```",
        json.dumps(tuned, indent=2),
        "```",
        "",
        "## Read this before quoting numbers",
        "",
    ])

    if split == "validation":
        lines.append(
            "- These values come from the same split used to tune lambda/tau, so they are "
            "optimistic. The sealed test split is the unbiased check."
        )

    lines.extend([
        f"- Only {results['n_cases']} cases: a single case moves success rate by "
        f"{100 / max(results['n_cases'], 1):.0f} points. Treat differences as indicative, not significant.",
        "- On single-shot datasets without multi-step workflow state, `stepwise_ml` receives default "
        "initial progress features and therefore matches `query_only_ml`.",
        "- Brier/ECE are over all (case, candidate) rows, with 5 uniform bins.",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------- Cost ledger ----
def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _summarize_calls(records: list[dict[str, Any]], latency_key: str) -> dict[str, Any]:
    successes = 0
    failures = 0
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    known_cost_sum = 0.0
    known_cost_count = 0
    total_latency_ms = 0.0

    for record in records:
        if record.get("status") == "success":
            successes += 1
        elif record.get("status") == "failed":
            failures += 1

        input_tokens += record.get("input_tokens") or 0
        output_tokens += record.get("output_tokens") or 0
        total_tokens += record.get("total_tokens") or 0
        total_latency_ms += record.get(latency_key) or 0.0

        cost = record.get("cost_usd")
        if cost is not None:
            known_cost_sum += float(cost)
            known_cost_count += 1

    return {
        "calls": len(records),
        "successes": successes,
        "failures": failures,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cost_usd_known": known_cost_sum,
        "calls_with_unknown_cost": len(records) - known_cost_count,
        "total_latency_s": round(total_latency_ms / 1000, 2),
    }


def build_cost_ledger(raw_runs: Path, usage_log: Path, training: dict[str, Any]) -> dict[str, Any]:
    """Aggregate W6-8 supervision labeling costs and W9-12 training costs."""
    raw_records = _read_jsonl(raw_runs)
    usage_records = _read_jsonl(usage_log)

    supervision_logged: list[dict[str, Any]] = []
    other_logged: list[dict[str, Any]] = []
    for record in usage_records:
        if record.get("call_role") == "supervision":
            supervision_logged.append(record)
        else:
            other_logged.append(record)

    labeling_summary = _summarize_calls(raw_records, "duration_ms")
    other_summary = _summarize_calls(other_logged, "latency_ms")

    return {
        "w6_8_labeling_runs": {"source": str(raw_runs), **labeling_summary},
        "usage_log_crosscheck_supervision_calls": {
            "source": str(usage_log),
            **_summarize_calls(supervision_logged, "latency_ms"),
            "note": "Same calls as above, logged by usage_tracker. Not added to totals.",
        },
        "usage_log_other_calls": {
            "note": "Earlier development/benchmark calls (not supervision labeling).",
            **other_summary,
        },
        "w9_12_training": training,
        "grand_total": {
            "api_cost_usd_known": (
                labeling_summary["cost_usd_known"]
                + other_summary["cost_usd_known"]
                + training.get("api_cost_usd", 0.0)
            ),
            "api_tokens": labeling_summary["total_tokens"] + other_summary["total_tokens"],
            "note": "labeling + other logged calls + training; supervision calls counted once.",
        },
    }


def write_cost_ledger_md(ledger: dict[str, Any], path: Path) -> None:
    labeling = ledger["w6_8_labeling_runs"]
    crosscheck = ledger["usage_log_crosscheck_supervision_calls"]
    other = ledger["usage_log_other_calls"]
    training = ledger["w9_12_training"]
    grand_total = ledger["grand_total"]

    training_meta = dict(training)
    training_meta.pop("api_cost_usd", None)

    lines = [
        "# Labeling + training cost ledger",
        "",
        "| Stage | Calls | OK / failed | Tokens | Known API cost (USD) | Unknown-cost calls | Time (s) |",
        "|---|---|---|---|---|---|---|",
        f"| W6-8 labeling (raw_runs.jsonl) | {labeling['calls']} | "
        f"{labeling['successes']} / {labeling['failures']} | {labeling['total_tokens']} | "
        f"{labeling['cost_usd_known']:.4f} | {labeling['calls_with_unknown_cost']} | {labeling['total_latency_s']} |",
        f"| Other logged dev/benchmark calls | {other['calls']} | "
        f"{other['successes']} / {other['failures']} | {other['total_tokens']} | "
        f"{other['cost_usd_known']:.4f} | {other['calls_with_unknown_cost']} | {other['total_latency_s']} |",
        f"| W9-12 training + calibration | 0 | - | 0 | "
        f"{training.get('api_cost_usd', 0.0):.4f} | - | {training.get('wall_clock_s', 0)} |",
        "",
        f"**Grand total known API cost: ${grand_total['api_cost_usd_known']:.4f}** "
        f"({grand_total['api_tokens']} tokens, supervision calls counted once).",
        "",
        "## Cross-check",
        f"`usage_log.jsonl` logged {crosscheck['calls']} supervision calls vs {labeling['calls']} rows in "
        f"`raw_runs.jsonl` (difference: {crosscheck['calls'] - labeling['calls']}). "
        "They describe the same runs and are not added twice.",
        "",
        "## Notes",
        "- All three models are `:free` OpenRouter tiers, so every known cost is $0.00. "
        "Runs that failed report no cost (unknown, not zero).",
        "- Training makes no API calls: it is local scikit-learn on a few dozen rows.",
        f"- Training details: `{json.dumps(training_meta)}`",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")