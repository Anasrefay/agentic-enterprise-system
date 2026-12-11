"""Build and verify a versioned routing-supervision dataset.

The build is a pure function of:

* the case catalog + scenario-family map,
* the versioned candidate configuration set,
* raw observation records (native runs or historical benchmark JSONL),
* the feature/label/split policy versions.

The output directory is immutable by convention: rebuilding the same version
requires ``force=True`` and produces a new content hash in the manifest.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from routing.supervision.features import (
    CATEGORICAL_VOCAB,
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    FORBIDDEN_FEATURE_NAMES,
    extract_state_features,
    feature_vector,
    feature_vector_names,
)
from routing.supervision.io import (
    DEFAULT_DATASETS_DIR,
    canonical_json,
    display_path,
    sha256_bytes,
    sha256_file,
    utc_now,
    write_json,
    write_jsonl,
)
from routing.supervision.labels import (
    DEFAULT_LABEL_POLICY,
    LABEL_POLICY_VERSION,
    LabelPolicy,
    build_labels,
)
from routing.supervision.observations import dedupe_latest
from routing.supervision.splits import (
    DEFAULT_SPLIT_RATIOS,
    DEFAULT_SPLIT_SEED,
    SPLITS,
    assign_case_splits,
    grouped_split,
    split_summary,
    validate_grouped_split,
)
from routing.supervision.types import (
    DATASET_SCHEMA_VERSION,
    CandidateConfig,
    DatasetBuildResult,
    RunObservation,
    TrainingCase,
)


_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class DatasetBuildError(ValueError):
    """Raised when the requested dataset cannot be built safely."""


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _coverage(
    cases: Iterable[TrainingCase],
    configs: Iterable[CandidateConfig],
    observations: Iterable[RunObservation],
) -> dict[str, Any]:
    expected = {
        (case.case_id, config.config_id)
        for case in cases
        for config in configs
    }
    observed = {(observation.case_id, observation.config_id) for observation in observations}
    missing = sorted(expected - observed)
    return {
        "expected_pairs": len(expected),
        "observed_pairs": len(expected & observed),
        "missing_pairs": [list(pair) for pair in missing],
        "complete": not missing,
    }


def _source_records(paths: Iterable[Path | str]) -> list[dict[str, Any]]:
    return [
        {"path": display_path(path), "sha256": sha256_file(path)}
        for path in paths
    ]


def _validate_version(dataset_version: str) -> None:
    if not _VERSION_RE.match(dataset_version):
        raise DatasetBuildError(
            f"Invalid dataset version '{dataset_version}'. "
            "Use letters, digits, dot, dash or underscore."
        )


def _row_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    split_rank = {split: index for index, split in enumerate(SPLITS)}
    return (
        split_rank[row["split"]],
        row["family"],
        row["case_id"],
        row["config_id"],
        row["repeat_index"],
    )


def _build_rows(
    cases: list[TrainingCase],
    configs: list[CandidateConfig],
    observations: list[RunObservation],
    case_to_split: Mapping[str, str],
    label_policy: LabelPolicy,
    dataset_version: str,
) -> list[dict[str, Any]]:
    case_by_id = {case.case_id: case for case in cases}
    config_by_id = {config.config_id: config for config in configs}
    rows: list[dict[str, Any]] = []

    for observation in observations:
        case = case_by_id.get(observation.case_id)
        config = config_by_id.get(observation.config_id)
        if case is None or config is None:
            continue

        features = extract_state_features(case)
        labels = build_labels(observation, label_policy)
        rows.append({
            "dataset_version": dataset_version,
            "dataset_schema_version": DATASET_SCHEMA_VERSION,
            "row_id": (
                f"{observation.case_id}::{observation.config_id}"
                f"::r{observation.repeat_index}"
            ),
            "case_id": observation.case_id,
            "family": case.family,
            "split": case_to_split[observation.case_id],
            "config_id": observation.config_id,
            "model_alias": config.model_alias,
            "repeat_index": observation.repeat_index,
            "features": features,
            "feature_vector": feature_vector(features),
            "labels": labels,
            "provenance": {
                "source": observation.source,
                "timestamp": observation.timestamp,
                "run_batch_id": observation.run_batch_id,
                "observation_status": observation.status,
                "requested_model": observation.requested_model,
                "resolved_model": observation.resolved_model,
                "provider_latency_ms": observation.provider_latency_ms,
            },
        })

    rows.sort(key=_row_sort_key)
    row_ids = [row["row_id"] for row in rows]
    duplicates = sorted(
        row_id for row_id, count in Counter(row_ids).items() if count > 1
    )
    if duplicates:
        raise DatasetBuildError(f"Duplicate dataset row ids: {duplicates}")
    return rows


def _config_summary(
    rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[row["config_id"]].append(row)

    summary: dict[str, dict[str, Any]] = {}
    for config_id in sorted(groups):
        config_rows = groups[config_id]
        successes = [
            row for row in config_rows if row["labels"]["validated_success"]
        ]
        durations = [
            row["labels"]["duration_ms"]
            for row in config_rows
            if row["labels"]["duration_known"]
        ]
        costs = [
            row["labels"]["cost_usd"]
            for row in config_rows
            if row["labels"]["cost_known"]
        ]
        summary[config_id] = {
            "rows": len(config_rows),
            "validated_successes": len(successes),
            "validated_success_rate": (
                round(len(successes) / len(config_rows), 4)
                if config_rows else 0.0
            ),
            "failures": sum(
                1 for row in config_rows
                if not row["labels"]["execution_success"]
            ),
            "avg_duration_ms": _mean(durations),
            "total_cost_usd": round(sum(costs), 8) if costs else None,
            "rows_with_unknown_duration": sum(
                1 for row in config_rows
                if not row["labels"]["duration_known"]
            ),
            "rows_with_unknown_cost": sum(
                1 for row in config_rows
                if not row["labels"]["cost_known"]
            ),
        }
    return summary


def build_dataset(
    cases: Iterable[TrainingCase],
    configs: Iterable[CandidateConfig],
    observations: Iterable[RunObservation],
    *,
    dataset_version: str,
    output_dir: Path | str = DEFAULT_DATASETS_DIR,
    observations_paths: Iterable[Path | str] = (),
    catalog_sources: Iterable[Path | str] = (),
    seed: int = DEFAULT_SPLIT_SEED,
    ratios: Mapping[str, float] = DEFAULT_SPLIT_RATIOS,
    label_policy: LabelPolicy = DEFAULT_LABEL_POLICY,
    require_complete: bool = True,
    locked_family_splits: Mapping[str, str] | None = None,
    expected_models: Mapping[str, str] | None = None,
    created_at: str | None = None,
    force: bool = False,
) -> DatasetBuildResult:
    """Build a versioned dataset directory and return its manifest summary."""
    _validate_version(dataset_version)
    case_list = list(cases)
    config_list = list(configs)
    if not case_list or not config_list:
        raise DatasetBuildError("At least one case and one candidate config are required.")

    case_ids = {case.case_id for case in case_list}
    config_ids = {config.config_id for config in config_list}

    unknown_configs = sorted(
        {observation.config_id for observation in observations} - config_ids
    )
    if unknown_configs:
        raise DatasetBuildError(
            f"Observations reference unknown candidate configs: {unknown_configs}"
        )

    filtered = dedupe_latest(
        observation
        for observation in observations
        if observation.case_id in case_ids and observation.config_id in config_ids
    )
    coverage = _coverage(case_list, config_list, filtered)
    if require_complete and not coverage["complete"]:
        missing = coverage["missing_pairs"]
        preview = ", ".join(f"{case}/{config}" for case, config in missing[:10])
        suffix = " ..." if len(missing) > 10 else ""
        raise DatasetBuildError(
            f"Missing {len(missing)} case/config observations: {preview}{suffix}"
        )

    observed_case_ids = {observation.case_id for observation in filtered}
    dataset_cases = [case for case in case_list if case.case_id in observed_case_ids]
    if not dataset_cases:
        raise DatasetBuildError("No observations matched the requested case set.")

    case_to_family = {case.case_id: case.family for case in dataset_cases}
    family_splits = grouped_split(
        case_to_family,
        seed=seed,
        ratios=ratios,
        locked_family_splits=locked_family_splits,
    )
    case_to_split = assign_case_splits(case_to_family, family_splits)
    validate_grouped_split(case_to_family, case_to_split)

    rows = _build_rows(
        dataset_cases,
        config_list,
        filtered,
        case_to_split,
        label_policy,
        dataset_version,
    )

    # Content hash covers exactly the bytes that will be written.
    row_lines = [
        canonical_json(row) for row in rows
    ]
    content = ("\n".join(row_lines) + "\n").encode("utf-8")
    content_hash = sha256_bytes(content)

    split_info = split_summary(case_to_family, case_to_split)
    for split in SPLITS:
        split_info[split]["rows"] = sum(
            1 for row in rows if row["split"] == split
        )

    config_summary = _config_summary(rows)
    warnings: list[str] = []
    if not coverage["complete"]:
        warnings.append(
            f"Incomplete coverage: {len(coverage['missing_pairs'])} case/config "
            "pairs have no observation."
        )
    unknown_durations = sum(
        1 for row in rows if not row["labels"]["duration_known"]
    )
    if unknown_durations:
        warnings.append(
            f"{unknown_durations} rows have an unknown duration "
            "(legacy failure records may not measure latency)."
        )
    unvalidated = sum(
        1 for row in rows
        if row["labels"]["validation_basis"] == "execution_only"
    )
    if unvalidated:
        warnings.append(
            f"{unvalidated} rows use execution-only validation because a "
            "quality evaluation was not available."
        )
    legacy_sources = sorted({
        row["provenance"]["source"] for row in rows
        if row["provenance"]["source"].endswith(".jsonl")
        and "raw_runs" not in row["provenance"]["source"]
    })
    if legacy_sources:
        warnings.append(f"Dataset includes imported legacy observations: {legacy_sources}")

    model_mismatches: list[dict[str, Any]] = []
    if expected_models:
        for observation in filtered:
            expected = expected_models.get(observation.config_id)
            if (
                expected
                and observation.requested_model
                and observation.requested_model != expected
            ):
                model_mismatches.append({
                    "case_id": observation.case_id,
                    "config_id": observation.config_id,
                    "observed_model": observation.requested_model,
                    "expected_model": expected,
                })
        if model_mismatches:
            warnings.append(
                f"{len(model_mismatches)} observations used a model that no "
                "longer matches the current candidate configuration."
            )

    manifest = {
        "dataset_version": dataset_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "label_policy_version": LABEL_POLICY_VERSION,
        "created_at": created_at or utc_now(),
        "content_sha256": content_hash,
        "sources": _source_records(observations_paths),
        "catalog_sources": _source_records(catalog_sources),
        "cases": [case.to_dict() for case in dataset_cases],
        "candidate_configs": [config.to_dict() for config in config_list],
        "expected_models": dict(expected_models or {}),
        "model_mismatches": model_mismatches,
        "label_policy": label_policy.to_dict(),
        "split_policy": {
            "type": "grouped_by_scenario_family",
            "seed": seed,
            "ratios": dict(ratios),
            "family_assignments": dict(sorted(family_splits.items())),
        },
        "counts": {
            "cases": len(dataset_cases),
            "families": len(family_splits),
            "configs": len(config_list),
            "rows": len(rows),
            "validated_successes": sum(
                1 for row in rows if row["labels"]["validated_success"]
            ),
            "failures": sum(
                1 for row in rows
                if not row["labels"]["execution_success"]
            ),
        },
        "coverage": coverage,
        "splits": split_info,
        "configs": config_summary,
        "warnings": warnings,
    }

    output_dir = Path(output_dir) / dataset_version
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists() and not force:
        raise DatasetBuildError(
            f"Dataset version already exists: {manifest_path}. "
            "Use force=True to rebuild it."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_dir / "rows.jsonl", rows)
    write_json(output_dir / "manifest.json", manifest)
    write_json(
        output_dir / "feature_schema.json",
        {
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "raw_features": list(FEATURE_NAMES),
            "vector_features": list(feature_vector_names()),
            "categorical_vocab": {
                name: list(values)
                for name, values in CATEGORICAL_VOCAB.items()
            },
            "forbidden_features": sorted(FORBIDDEN_FEATURE_NAMES),
            "notes": (
                "Features come only from request text plus caller-supplied "
                "category/difficulty. Labels, identifiers, model choice, "
                "tokens, latency, cost, response and evaluation are excluded."
            ),
        },
    )
    write_json(
        output_dir / "family_splits.json",
        {
            "type": "grouped_by_scenario_family",
            "seed": seed,
            "ratios": dict(ratios),
            "families": {
                family: {
                    "split": split,
                    "cases": sorted(
                        case_id for case_id, value in case_to_family.items()
                        if value == family
                    ),
                }
                for family, split in sorted(family_splits.items())
            },
        },
    )

    # Verify the bytes we just wrote, not just the in-memory rows.
    written_hash = sha256_file(output_dir / "rows.jsonl")
    if written_hash != content_hash:
        raise DatasetBuildError(
            "Rows file content hash changed during write "
            f"({written_hash} != {content_hash})."
        )

    return DatasetBuildResult(
        dataset_dir=str(output_dir),
        rows_path=str(output_dir / "rows.jsonl"),
        manifest_path=str(manifest_path),
        manifest=manifest,
    )


def load_dataset_rows(dataset_dir: Path | str) -> list[dict[str, Any]]:
    from routing.supervision.io import read_jsonl

    return read_jsonl(Path(dataset_dir) / "rows.jsonl")


def verify_dataset(dataset_dir: Path | str) -> dict[str, Any]:
    """Re-check a built dataset for leakage, grouping and manifest integrity."""
    dataset_dir = Path(dataset_dir)
    errors: list[str] = []
    warnings: list[str] = []

    manifest_path = dataset_dir / "manifest.json"
    if not manifest_path.exists():
        return {
            "ok": False,
            "dataset_dir": str(dataset_dir),
            "errors": [f"Missing manifest: {manifest_path}"],
            "warnings": [],
        }

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rows = load_dataset_rows(dataset_dir)
    schema_path = dataset_dir / "feature_schema.json"
    feature_schema = (
        json.loads(schema_path.read_text(encoding="utf-8"))
        if schema_path.exists()
        else {}
    )

    if sha256_file(dataset_dir / "rows.jsonl") != manifest.get("content_sha256"):
        errors.append("rows.jsonl content hash does not match manifest.")

    vector_names = feature_schema.get("vector_features", [])
    raw_features = set(feature_schema.get("raw_features", []))
    if raw_features != set(FEATURE_NAMES):
        errors.append("feature_schema.json raw feature list is out of date.")
    if vector_names != list(feature_vector_names()):
        errors.append("feature_schema.json vector feature list is out of date.")

    family_to_split: dict[str, set[str]] = defaultdict(set)
    case_to_family: dict[str, str] = {}
    seen_row_ids: set[str] = set()
    split_counts = Counter()

    for index, row in enumerate(rows, start=1):
        row_id = row.get("row_id", f"<row {index}>")
        if row_id in seen_row_ids:
            errors.append(f"Duplicate row id: {row_id}")
        seen_row_ids.add(row_id)

        features = row.get("features", {})
        if set(features) != set(FEATURE_NAMES):
            errors.append(f"{row_id}: feature keys do not match the schema.")
        leaked = sorted(set(features) & FORBIDDEN_FEATURE_NAMES)
        if leaked:
            errors.append(f"{row_id}: forbidden features present: {leaked}")

        try:
            encoded = feature_vector(features)
        except Exception as error:  # noqa: BLE001 - report as verification error
            errors.append(f"{row_id}: cannot encode features: {error}")
        else:
            if encoded != row.get("feature_vector"):
                errors.append(f"{row_id}: stored feature vector is inconsistent.")

        split = row.get("split")
        if split not in SPLITS:
            errors.append(f"{row_id}: unknown split '{split}'.")
        split_counts[split] += 1

        family = row.get("family")
        case_id = row.get("case_id")
        if not family or not case_id:
            errors.append(f"{row_id}: missing family or case_id.")
            continue
        family_to_split[family].add(split)
        previous_family = case_to_family.setdefault(case_id, family)
        if previous_family != family:
            errors.append(
                f"{row_id}: case '{case_id}' has conflicting families "
                f"'{previous_family}' and '{family}'."
            )

        labels = row.get("labels", {})
        for key in ("validated_success", "duration_ms", "cost_usd"):
            if key not in labels:
                errors.append(f"{row_id}: label '{key}' is missing.")

    for family, splits in family_to_split.items():
        if len(splits) > 1:
            errors.append(
                f"Scenario family '{family}' spans multiple splits: {sorted(splits)}"
            )

    if manifest.get("counts", {}).get("rows") != len(rows):
        errors.append("Manifest row count does not match rows.jsonl.")
    if manifest.get("dataset_version") != dataset_dir.name:
        errors.append("Manifest dataset_version does not match the directory name.")

    for split in SPLITS:
        expected = manifest.get("splits", {}).get(split, {}).get("rows")
        if expected is not None and expected != split_counts.get(split, 0):
            errors.append(
                f"Manifest row count for split '{split}' is {expected}, "
                f"found {split_counts.get(split, 0)}."
            )

    if not rows:
        warnings.append("Dataset contains no rows.")
    if manifest.get("coverage", {}).get("complete") is False:
        warnings.append("Dataset coverage is incomplete.")

    return {
        "ok": not errors,
        "dataset_dir": str(dataset_dir),
        "dataset_version": manifest.get("dataset_version"),
        "rows": len(rows),
        "families": len(family_to_split),
        "splits": dict(split_counts),
        "errors": errors,
        "warnings": warnings,
        "manifest": manifest,
    }


def manifest_to_dict(result: DatasetBuildResult) -> dict[str, Any]:
    return asdict(result)
