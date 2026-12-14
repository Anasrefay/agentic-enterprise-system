"""Train, calibrate, compare, and freeze the learned routing selector.

Fits on train, tunes lambda/tau on validation, and freezes the best ML mode.
The test split is only read when --eval-test is passed (after freezing).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from routing.selector.evaluate import (
    build_cases,
    build_cost_ledger,
    compare_on_split,
    plot_calibration,
    probability_metrics,
    train_matrices,
    tune,
    write_cost_ledger_md,
    write_validation_summary,
)
from routing.selector.features_stepwise import MODES
from routing.selector.freeze import freeze_selector, load_frozen_selector
from routing.selector.model import CandidateEstimator, Selector
from routing.supervision.dataset import load_dataset_view


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument(
        "--raw-runs",
        type=Path,
        default=PROJECT_ROOT / "experiments/supervision/raw_runs.jsonl",
    )
    parser.add_argument(
        "--usage-log",
        type=Path,
        default=PROJECT_ROOT / "experiments/usage_log.jsonl",
    )
    parser.add_argument(
        "--C",
        type=float,
        default=1.0,
        help="Inverse L2 strength of the logistic regression.",
    )
    parser.add_argument(
        "--eval-test",
        action="store_true",
        help="Also score the frozen model on the sealed test split.",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()

    # 1. Load train and validation splits only (keep test sealed).
    train_view = load_dataset_view(args.dataset, "train")
    val_view = load_dataset_view(args.dataset, "validation")

    # 2. Train, calibrate, tune, and plot reliability for both modes.
    selectors: dict[str, Selector] = {}
    tuned_all: dict[str, dict[str, Any]] = {}
    prob_metrics: dict[str, dict[str, Any]] = {}

    for mode in MODES:
        X, configs, groups, success, costs = train_matrices(train_view, mode)
        estimator = CandidateEstimator(mode, C=args.C).fit(
            X, configs, groups, success, costs
        )

        val_cases = build_cases(val_view, mode)
        tuned = tune(estimator, val_cases)
        selectors[mode] = Selector(
            estimator,
            lambda_c=tuned["lambda_c"],
            tau_prob=tuned["tau_prob"],
            tau_margin=tuned["tau_margin"],
        )

        mode_tuning = dict(tuned)
        mode_tuning["calibration"] = estimator.calibration
        tuned_all[mode] = mode_tuning

        prob_metrics[mode] = probability_metrics(estimator, val_view, mode)
        plot_calibration(
            prob_metrics[mode],
            mode,
            output_dir / f"calibration_{mode}.png",
        )

    # 3. Compare all 4 policies on validation and write summary reports.
    results = compare_on_split(val_view, selectors)
    results["tuned"] = tuned_all
    results["reliability_points"] = dict(prob_metrics)
    (output_dir / "validation_results.json").write_text(
        json.dumps(results, indent=2),
        encoding="utf-8",
    )
    write_validation_summary(results, tuned_all, output_dir / "validation_summary.md")

    # 4. Pick and freeze the winning ML mode (higher success, lower Brier, tie -> query_only).
    winner = MODES[0]
    best_rank: tuple[float, float, bool] | None = None
    for mode in MODES:
        policy_stats = results["policies"][f"{mode}_ml"]
        current_rank = (
            policy_stats["success_rate"],
            -policy_stats["brier"],
            mode == "query_only",
        )
        if best_rank is None or current_rank > best_rank:
            best_rank = current_rank
            winner = mode

    freeze_selector(
        selectors[winner],
        output_dir,
        args.dataset,
        tuned_all[winner],
        train_view.feature_names,
    )

    # 5. Record labeling + training cost ledger.
    training_summary = {
        "wall_clock_s": round(time.perf_counter() - started, 2),
        "api_calls": 0,
        "api_cost_usd": 0.0,
        "train_rows": len(train_view),
        "validation_rows": len(val_view),
        "modes_trained": list(MODES),
        "frozen_mode": winner,
    }
    ledger = build_cost_ledger(args.raw_runs, args.usage_log, training_summary)
    (output_dir / "cost_ledger.json").write_text(
        json.dumps(ledger, indent=2),
        encoding="utf-8",
    )
    write_cost_ledger_md(ledger, output_dir / "cost_ledger.md")

    # 6. Optional final evaluation on the sealed test split (only after freezing).
    if args.eval_test:
        frozen_selector = load_frozen_selector(output_dir)
        test_view = load_dataset_view(args.dataset, "test")
        test_results = compare_on_split(test_view, {frozen_selector.mode: frozen_selector})
        (output_dir / "test_results.json").write_text(
            json.dumps(test_results, indent=2),
            encoding="utf-8",
        )
        write_validation_summary(
            test_results,
            tuned_all[winner],
            output_dir / "test_summary.md",
            split="test",
        )

    print(f"Frozen mode: {winner}\nArtifacts written to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())