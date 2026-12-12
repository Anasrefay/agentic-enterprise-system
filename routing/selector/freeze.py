"""Freeze and reload a trained selector bundle with SHA-256 integrity checks."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib

from routing.selector.features_stepwise import feature_names_for
from routing.selector.model import Selector

MODEL_FILE = "frozen_selector.joblib"
MANIFEST_FILE = "frozen_manifest.json"
SELECTOR_VERSION = "selector-1.0"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _learned_parameters(selector: Selector) -> dict[str, Any]:
    """Serialize learned weights, Platt calibration parameters, and cost models."""
    est = selector.estimator
    params: dict[str, Any] = {
        "constant_p": est.constant_p,
        "C": est.C,
    }

    if est.raw_model is not None:
        logistic = est.raw_model.named_steps["lr"]
        params["logistic_regression"] = {
            "coef": logistic.coef_[0].tolist(),
            "intercept": float(logistic.intercept_[0]),
        }

    calibration_info: dict[str, Any] = {"method": est.calibration}
    calibrated_folds = getattr(est.model, "calibrated_classifiers_", None)
    if calibrated_folds:
        # Platt scaling formula: p = 1 / (1 + exp(a * score + b))
        sigmoid_folds: list[dict[str, float]] = []
        for fold in calibrated_folds:
            sigmoid_folds.append({
                "a": float(fold.calibrators[0].a_),
                "b": float(fold.calibrators[0].b_),
            })
        calibration_info["sigmoid_per_fold"] = sigmoid_folds
    params["calibration"] = calibration_info

    serialized_cost_models: dict[str, Any] = {}
    for candidate, (kind, model_or_value) in est.cost_models.items():
        if kind == "mean":
            serialized_cost_models[candidate] = {
                "kind": "mean",
                "value": model_or_value,
            }
        else:
            ridge = model_or_value.named_steps["ridge"]
            serialized_cost_models[candidate] = {
                "kind": "ridge",
                "coef": ridge.coef_.tolist(),
                "intercept": float(ridge.intercept_),
            }

    params["cost_models"] = serialized_cost_models
    params["cost_scale"] = est.cost_scale
    return params


def freeze_selector(
    selector: Selector,
    output_dir: Path,
    dataset_dir: Path,
    tuned: dict[str, Any],
    query_feature_names: tuple[str, ...],
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / MODEL_FILE
    joblib.dump(selector, model_path)

    dataset_manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest = {
        "selector_version": SELECTOR_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_file": MODEL_FILE,
        "model_sha256": _sha256(model_path),
        "feature_mode": selector.mode,
        "feature_names": list(feature_names_for(selector.mode, query_feature_names)),
        "dataset": {
            "dir": str(dataset_dir),
            "dataset_version": dataset_manifest.get("dataset_version"),
            "rows_sha256": _sha256(dataset_dir / "rows.jsonl"),
            "manifest_sha256": _sha256(dataset_dir / "manifest.json"),
            "fit_split": "train",
            "tuned_on_split": "validation",
            "n_train_rows": selector.estimator.n_train_rows,
        },
        "thresholds": {
            "tau_prob": selector.tau_prob,
            "tau_margin": selector.tau_margin,
        },
        "lambda_c": selector.lambda_c,
        "tuning": tuned,
        "learned_parameters": _learned_parameters(selector),
        "usage": "load_frozen_selector(dir).predict_route(task_id, text)",
    }

    manifest_path = output_dir / MANIFEST_FILE
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def load_frozen_selector(output_dir: Path | str) -> Selector:
    """Reload a frozen selector and verify its SHA-256 digest against the manifest."""
    output_dir = Path(output_dir)
    manifest = json.loads((output_dir / MANIFEST_FILE).read_text(encoding="utf-8"))
    model_path = output_dir / manifest["model_file"]

    if _sha256(model_path) != manifest["model_sha256"]:
        raise ValueError("Frozen model hash does not match the manifest; file was modified.")

    return joblib.load(model_path)