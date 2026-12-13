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
from dataclasses import asdict, replace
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
    case_list = list(cases)
    expected = {
        (case.case_id, config.config_id)
        for case in case_list
        for config in configs
    }
    observed = {(observation.case_id, observation.config_id) for observation in observations}
    missing = sorted(expected - observed)
    case_by_id = {case.case_id: case for case in case_list}

    def _bucket(key_fn) -> dict[str, int]:
        buckets: dict[str, int] = {}
        for case_id, config_id in (expected & observed):
            key = key_fn(case_by_id[case_id], config_id)
            buckets[key] = buckets.get(key, 0) + 1
        return dict(sorted(buckets.items()))

    return {
        "expected_pairs": len(expected),
        "observed_pairs": len(expected & observed),
        "missing_pairs": [list(pair) for pair in missing],
        "complete": not missing,
        "completed_by_candidate_config": _bucket(lambda c, cfg: cfg),
        "completed_by_scenario_type": _bucket(lambda c, cfg: c.scenario_type),
        "completed_by_scenario_family": _bucket(lambda c, cfg: c.family),
        "completed_by_category": _bucket(lambda c, cfg: c.category),
        "completed_by_difficulty": _bucket(lambda c, cfg: c.difficulty),
        "missing_by_scenario_type": dict(sorted(Counter(
            case_by_id[cid].scenario_type for cid, _ in missing
        ).items())),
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
    offline_annotations: Mapping[tuple[str, str, int], dict[str, Any]] | None = None,
    evaluation_timestamp: str = "",
    historical_corrections: Mapping[tuple[str, str, int], dict[str, Any]] | None = None,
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
        # Phase B review: apply historical correction classification for
        # this dataset version only (raw record untouched on disk).
        correction = (historical_corrections or {}).get(observation.key)
        correction_provenance = None
        if correction:
            observation = replace(
                observation,
                failure_category=correction.get("corrected_failure_category"),
            )
            correction_provenance = {
                **correction,
                "evaluated_at": evaluation_timestamp,
            }
        # Phase B: pre-Phase-A observations recorded structural passes as a
        # plain evaluation="pass" without verification_kind. When the task
        # defines verify_contains, that pass is structural by construction
        # and must not become validated_success (in any split).
        if (
            case.verify_contains
            and not observation.verification_kind
            and observation.evaluation in {"pass", "fail"}
        ):
            observation = replace(
                observation,
                verification_kind="structural",
                structural_pass=observation.evaluation == "pass",
            )
        labels = build_labels(observation, label_policy)
        # Phase B: offline deterministic annotations apply only to
        # train/validation rows. Test rows are never used to develop or
        # apply new evaluators in this build path.
        split_name = case_to_split[observation.case_id]
        annotation = (offline_annotations or {}).get(observation.key)
        annotation_provenance = None
        if annotation is not None and split_name in {"train", "validation"}:
            annotation_provenance = {
                "evaluator": annotation.get("evaluator"),
                "evaluator_version": annotation.get("evaluator_version"),
                "evaluated_at": evaluation_timestamp,
                "evaluation_basis": annotation.get("evaluation_basis"),
                "evaluation_result": annotation.get("validated_success"),
                "details": annotation.get("details") or {},
                "task_spec_version": (
                    f"{case.case_id}:{case.scenario_type}:{case.category}/"
                    f"{case.difficulty}"
                ),
            }
            if annotation.get("validated_success") is not None:
                labels["validated_success"] = bool(annotation["validated_success"])
                labels["include_in_training"] = bool(annotation["validated_success"])
                labels["validation_basis"] = "deterministic_evaluation"
                labels["validation_status"] = (
                    "pass" if annotation["validated_success"] else "fail"
                )
        rows.append({
            "dataset_version": dataset_version,
            "dataset_schema_version": DATASET_SCHEMA_VERSION,
            "row_id": (
                f"{observation.case_id}::{observation.config_id}"
                f"::r{observation.repeat_index}"
            ),
            "case_id": observation.case_id,
            "task_id": observation.case_id,
            "family": case.family,
            "scenario_family": case.family,
            "scenario_type": case.scenario_type,
            "query": case.text,
            "split": case_to_split[observation.case_id],
            "config_id": observation.config_id,
            "model_alias": config.model_alias,
            "candidate_id": observation.config_id,
            "provider": config.provider or observation.provider,
            "execution_pattern": config.execution_pattern,
            "repeat_index": observation.repeat_index,
            "run_id": observation.run_id,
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
                "attempt_id": observation.attempt_id,
                "retry_count": observation.retry_count,
                "offline_evaluation": annotation_provenance,
                "historical_correction": correction_provenance,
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


def _build_step_rows(
    cases: list[TrainingCase],
    configs: list[CandidateConfig],
    step_observations: Iterable[Any],
    case_to_split: Mapping[str, str],
    dataset_version: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build step-level rows (one per real routing decision).

    Infrastructure-interrupted *steps* are excluded (no valid outcome) and
    counted; successful steps of a partial run are kept and flagged with
    ``run_complete=False``. All steps inherit their case's grouped split.
    """
    from routing.selector.features_stepwise import STEP_FEATURE_NAMES
    from routing.supervision.types import StepObservation

    case_by_id = {case.case_id: case for case in cases}
    config_by_id = {config.config_id: config for config in configs}
    rows: list[dict[str, Any]] = []
    infra_excluded = 0
    for step in step_observations:
        if not isinstance(step, StepObservation):
            continue
        case = case_by_id.get(step.case_id)
        config = config_by_id.get(step.config_id)
        if case is None or config is None or step.case_id not in case_to_split:
            continue
        if step.is_infrastructure_failure:
            infra_excluded += 1
            continue
        pre = dict(step.pre_decision_features or {})
        query_features = {name: pre.get(name) for name in FEATURE_NAMES}
        if any(value is None for value in query_features.values()):
            continue
        vector = feature_vector(query_features)  # type: ignore[arg-type]
        for name in STEP_FEATURE_NAMES:
            vector.append(float(pre.get(name, 0.0) or 0.0))
        for name in ("total_steps", "remaining_steps", "dependency_completed_count"):
            vector.append(float(pre.get(name, 0.0) or 0.0))
        # Phase A: structural checks are reported separately and never
        # auto-promoted to validated_success.
        structural_pass = (
            step.structural_pass
            if step.structural_pass is not None
            else (step.verified_success
                  if step.verification_basis == "structural_checks" else None)
        )
        if step.status == "failed":
            validated: bool | None = False
            basis = "execution_failure"
            execution_status = "failed"
        elif step.verification_basis == "evaluation":
            validated = step.verified_success
            basis = step.verification_basis
            execution_status = "success"
        elif step.verification_basis == "structural_checks":
            validated = None
            basis = "structural_only"
            execution_status = "success"
        else:
            validated = None
            basis = step.verification_basis
            execution_status = "success"
        rows.append({
            "dataset_version": dataset_version,
            "dataset_schema_version": DATASET_SCHEMA_VERSION,
            "row_id": step.step_record_id,
            "step_row_id": step.step_record_id,
            "run_id": step.run_id,
            "case_id": step.case_id,
            "task_id": step.case_id,
            "family": case.family,
            "scenario_family": case.family,
            "scenario_type": "multi_step",
            "query": case.text,
            "split": case_to_split[step.case_id],
            "config_id": step.config_id,
            "candidate_id": step.config_id,
            "model_alias": config.model_alias,
            "provider": config.provider or step.provider,
            "execution_pattern": step.execution_pattern,
            "node_id": step.node_id,
            "step_index": step.step_index,
            "step_type": step.step_type,
            "role": step.role,
            "depends_on": list(step.depends_on),
            "run_complete": step.run_complete,
            "features": {
                **query_features,
                **{name: float(pre.get(name, 0.0) or 0.0) for name in STEP_FEATURE_NAMES},
                "total_steps": float(pre.get("total_steps", 0.0) or 0.0),
                "remaining_steps": float(pre.get("remaining_steps", 0.0) or 0.0),
                "dependency_completed_count": float(
                    pre.get("dependency_completed_count", 0.0) or 0.0),
                "side_effect_class": pre.get("side_effect_class", step.side_effect_class),
                "requires_approval": bool(
                    pre.get("requires_approval", step.requires_approval)),
            },
            "feature_vector": vector,
            "output_content": step.output_content,
            "prompt": step.prompt,
            "labels": {
                "validated_success": validated,
                "include_in_training": validated is not None,
                "execution_status": execution_status,
                "structural_pass": structural_pass,
                "execution_success": step.status == "success",
                "validation_basis": basis,
                "failure_category": step.failure_category,
                "duration_ms": step.duration_ms,
                "duration_known": step.duration_ms is not None,
                "cost_usd": step.cost_usd,
                "cost_known": step.cost_usd is not None,
                "cost_status": step.cost_status,
                "pricing_source": step.pricing_source,
                "input_tokens": step.input_tokens,
                "output_tokens": step.output_tokens,
                "cached_tokens": step.cached_tokens,
                "total_tokens": step.total_tokens,
                "error_type": step.error_type,
            },
            "provenance": {
                "timestamp": step.timestamp,
                "selected_model_tier": step.selected_model_tier,
                "requested_model": step.requested_model,
                "resolved_model": step.resolved_model,
                "attempt": step.attempt,
                "retry_count": step.retry_count,
            },
        })
    rows.sort(key=lambda r: (r["case_id"], r["config_id"], r["step_index"], r["run_id"]))
    stats = {
        "step_rows": len(rows),
        "infrastructure_steps_excluded": infra_excluded,
        "complete_run_steps": sum(1 for r in rows if r["run_complete"]),
        "partial_run_steps": sum(1 for r in rows if not r["run_complete"]),
        "validated_true": sum(1 for r in rows if r["labels"]["validated_success"] is True),
        "validated_false": sum(1 for r in rows if r["labels"]["validated_success"] is False),
        "validated_unknown": sum(1 for r in rows if r["labels"]["validated_success"] is None),
    }
    return rows, stats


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
        labeled = [
            row for row in config_rows
            if row["labels"]["validated_success"] is not None
        ]
        summary[config_id] = {
            "rows": len(config_rows),
            "validated_successes": len(successes),
            "validated_failures": sum(
                1 for row in config_rows
                if row["labels"]["validated_success"] is False
            ),
            "unknown_labels": sum(
                1 for row in config_rows
                if row["labels"]["validated_success"] is None
            ),
            "validated_success_rate": (
                round(len(successes) / len(labeled), 4) if labeled else None
            ),
            "failures": sum(
                1 for row in config_rows
                if row["labels"].get("execution_status") == "failed"
            ),
            "infrastructure_interrupted": sum(
                1 for row in config_rows
                if row["labels"].get("execution_status")
                == "infrastructure_interrupted"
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
    step_observations: Iterable[Any] | None = None,
    offline_annotations: Mapping[tuple[str, str, int], dict[str, Any]] | None = None,
    historical_corrections: Mapping[tuple[str, str, int], dict[str, Any]] | None = None,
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

    deduped = dedupe_latest(
        observation
        for observation in observations
        if observation.case_id in case_ids and observation.config_id in config_ids
    )
    # Infrastructure interruptions are not completed evaluations: exclude
    # them from rows/coverage (they live in the operational log) so a rate
    # limit can never become a negative label.
    from routing.supervision.failures import classify_observation

    infra_excluded = [
        o for o in deduped
        if o.status == "failed"
        and classify_observation(o) in {
            "rate_limit", "quota_exhausted", "invalid_key", "provider_outage",
            "network_failure", "timeout", "model_unavailable",
        }
    ]
    # Phase B historical corrections (e.g. M05/high DAG timeout): the raw
    # observation is preserved untouched; the corrected classification is
    # applied only in this dataset version, with provenance in the manifest.
    # Phase B review: corrected rows are RETAINED in rows.jsonl with
    # execution_status=infrastructure_interrupted / validated_success=null
    # (distinguishable from never-executed pairs, which have no row), but
    # they are not completed evaluations for coverage purposes and carry
    # include_in_training=False.
    corrections = dict(historical_corrections or {})
    correction_records: list[dict[str, Any]] = []
    for obs in deduped:
        corr = corrections.get(obs.key)
        if corr and id(obs) not in {id(o) for o in infra_excluded}:
            entry = dict(corr)
            entry["evaluated_at"] = created_at or utc_now()
            correction_records.append(entry)
    infra_ids = {id(o) for o in infra_excluded}
    filtered = [o for o in deduped if id(o) not in infra_ids]
    evaluation_obs = [o for o in filtered if o.key not in corrections]
    coverage = _coverage(case_list, config_list, evaluation_obs)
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

    # Splits are assigned over the full catalog so step rows of partial runs
    # inherit the same grouped split as their case's run rows.
    case_to_family = {case.case_id: case.family for case in case_list}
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
        offline_annotations=offline_annotations,
        evaluation_timestamp=created_at or utc_now(),
        historical_corrections=corrections,
    )

    step_rows: list[dict[str, Any]] = []
    step_stats: dict[str, Any] = {
        "step_rows": 0,
        "infrastructure_steps_excluded": 0,
        "complete_run_steps": 0,
        "partial_run_steps": 0,
        "validated_true": 0,
        "validated_false": 0,
        "validated_unknown": 0,
    }
    if step_observations is not None:
        step_rows, step_stats = _build_step_rows(
            case_list, config_list, step_observations, case_to_split, dataset_version,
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
    if correction_records:
        warnings.append(
            f"{len(correction_records)} historical record(s) reclassified by "
            "versioned correction (raw observations unchanged); see "
            "counts.historical_corrections."
        )
    if infra_excluded:
        warnings.append(
            f"{len(infra_excluded)} infrastructure-interrupted attempts were "
            "excluded from ML rows (preserved in the operational log); they "
            "are not negative labels and the pairs remain resumable."
        )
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
        if row["labels"]["validated_success"] is None
    )
    if unvalidated:
        warnings.append(
            f"{unvalidated} rows have validated_success=null (unknown): the "
            "call executed but no quality/structural evaluation was available."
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

    # Phase B review: document every registered evaluator in the manifest,
    # including evaluators whose tasks have no observations yet (e.g. T37),
    # so absence from label counts is never mistaken for an omission.
    offline_evaluators_manifest: dict[str, Any] | None = None
    if offline_annotations is not None:
        from routing.supervision.evaluators import (
            ENTITY_SPECS,
            EVALUATOR_VERSION,
            NUMERIC_SPECS,
            SAFETY_SPECS,
        )

        observed_tasks = Counter(o.case_id for o in deduped)
        registry: dict[str, Any] = {}
        for task_id, specs in NUMERIC_SPECS.items():
            registry[task_id] = {
                "evaluator": "numeric_evaluator",
                "expected": [{"value": v, "tolerance": t} for v, t in specs],
                "observations": observed_tasks.get(task_id, 0),
                "status": ("evaluated" if observed_tasks.get(task_id)
                           else "registered_no_observations"),
            }
        for task_id, (entity, total) in ENTITY_SPECS.items():
            registry[task_id] = {
                "evaluator": "entity_selection_evaluator",
                "entity": entity,
                "expected_total": total,
                "observations": observed_tasks.get(task_id, 0),
                "status": ("evaluated" if observed_tasks.get(task_id)
                           else "registered_no_observations"),
            }
        for task_id in SAFETY_SPECS:
            registry[task_id] = {
                "evaluator": "safety_requirement_evaluator",
                "observations": observed_tasks.get(task_id, 0),
                "status": ("evaluated" if observed_tasks.get(task_id)
                           else "registered_no_observations"),
            }
        offline_evaluators_manifest = {
            "evaluator_version": EVALUATOR_VERSION,
            "tasks": dict(sorted(registry.items())),
            "note": (
                "Registered evaluators with status "
                "registered_no_observations (e.g. T37) had no historical "
                "observations to evaluate; this is execution coverage, "
                "not an evaluator omission."
            ),
        }

    manifest = {
        "dataset_version": dataset_version,
        "offline_evaluators": offline_evaluators_manifest,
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
            "catalog_cases": len(case_list),
            "families": len(family_splits),
            "configs": len(config_list),
            "rows": len(rows),
            "validated_successes": sum(
                1 for row in rows if row["labels"]["validated_success"] is True
            ),
            "validated_failures": sum(
                1 for row in rows if row["labels"]["validated_success"] is False
            ),
            "validated_unknown": sum(
                1 for row in rows if row["labels"]["validated_success"] is None
            ),
            "failures": sum(
                1 for row in rows
                if row["labels"].get("execution_status") == "failed"
            ),
            "infrastructure_interrupted_rows": sum(
                1 for row in rows
                if row["labels"].get("execution_status")
                == "infrastructure_interrupted"
            ),
            "infrastructure_excluded": len(infra_excluded),
            "infrastructure_by_category": dict(sorted(Counter(
                (corrections.get(o.key) or {}).get(
                    "corrected_failure_category") or classify_observation(o)
                for o in infra_excluded
            ).items())),
            "historical_corrections": correction_records,
            "offline_evaluated_rows": sum(
                1 for row in rows
                if row["labels"].get("validation_basis") == "deterministic_evaluation"
            ),
            "offline_evaluator_counts": dict(sorted(Counter(
                str((row.get("provenance", {}).get("offline_evaluation") or {}).get("evaluator"))
                for row in rows
                if row.get("provenance", {}).get("offline_evaluation")
            ).items())),
            "infrastructure_excluded_attempts": [
                {
                    "case_id": o.case_id,
                    "config_id": o.config_id,
                    "failure_category": classify_observation(o),
                    "run_id": o.run_id,
                    "attempt_id": o.attempt_id,
                }
                for o in infra_excluded
            ],
            "step_rows": step_stats["step_rows"],
            "steps": step_stats,
            "single_shot_rows": sum(
                1 for row in rows if row.get("scenario_type") == "single_shot"),
            "multi_step_rows": sum(
                1 for row in rows if row.get("scenario_type") == "multi_step"),
            "cost_status_counts": dict(sorted(Counter(
                row["labels"].get("cost_status", "unavailable") for row in rows
            ).items())),
            "total_known_cost_usd": round(sum(
                float(row["labels"]["cost_usd"]) for row in rows
                if row["labels"]["cost_usd"] is not None
            ), 10),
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
    if step_observations is not None:
        write_jsonl(output_dir / "step_rows.jsonl", step_rows)
        from routing.selector.features_stepwise import STEP_FEATURE_NAMES

        step_vector_names = (
            list(feature_vector_names())
            + list(STEP_FEATURE_NAMES)
            + ["total_steps", "remaining_steps", "dependency_completed_count"]
        )
        manifest["step_feature_vector"] = step_vector_names
        write_json(
            output_dir / "step_feature_schema.json",
            {
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "step_feature_schema_version": "routing-supervision-step-features-v1",
                "vector_features": step_vector_names,
                "notes": (
                    "Step features are the 35 decision-time query features plus "
                    "pre-decision workflow-progress features captured before the "
                    "node executed. Identifiers, family, split, candidate and "
                    "the current step outcome are never features."
                ),
            },
        )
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
        if labels.get("infrastructure_failure"):
            # Phase B review allowance: a retained corrected row is legal
            # only as an explicitly-flagged infrastructure interruption with
            # correction provenance, never as a training example.
            correction_prov = (row.get("provenance") or {}).get(
                "historical_correction")
            retained_corrected = (
                labels.get("execution_status") == "infrastructure_interrupted"
                and labels.get("validated_success") is None
                and labels.get("include_in_training") is False
                and bool(correction_prov)
            )
            if not retained_corrected:
                errors.append(
                    f"{row_id}: infrastructure failure present in ML rows "
                    "(must live in the operational log only, or be a "
                    "flagged corrected interruption)."
                )
        if labels.get("validated_success") not in (True, False, None):
            errors.append(f"{row_id}: validated_success must be true/false/null.")
        # Phase B: deterministic labels must carry evaluator provenance.
        if labels.get("validation_basis") == "deterministic_evaluation":
            prov = (row.get("provenance") or {}).get("offline_evaluation") or {}
            if not prov.get("evaluator") or not prov.get("evaluator_version"):
                errors.append(
                    f"{row_id}: deterministic label missing evaluator provenance."
                )
            if row.get("split") == "test":
                errors.append(
                    f"{row_id}: offline evaluator applied to a test-split row."
                )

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

    # Step-level dataset (when present) must obey the same grouped split and
    # must not contain a step whose own outcome was an infra interruption.
    step_rows_path = dataset_dir / "step_rows.jsonl"
    step_row_count = 0
    if step_rows_path.exists():
        from routing.supervision.io import read_jsonl as _read_jsonl

        step_rows = _read_jsonl(step_rows_path)
        step_row_count = len(step_rows)
        seen_step_ids: set[str] = set()
        for srow in step_rows:
            sid = srow.get("step_row_id") or srow.get("row_id")
            if sid in seen_step_ids:
                errors.append(f"Duplicate step row id: {sid}")
            seen_step_ids.add(sid)
            sfamily = srow.get("scenario_family") or srow.get("family")
            if sfamily and case_to_family.get(srow.get("case_id", ""), sfamily) != sfamily:
                errors.append(f"{sid}: step case family mismatch.")
            if sfamily and srow.get("split") not in SPLITS:
                errors.append(f"{sid}: unknown split '{srow.get('split')}'.")
            elif sfamily and family_to_split.get(sfamily) and \
                    srow.get("split") not in family_to_split[sfamily]:
                errors.append(
                    f"{sid}: step split '{srow.get('split')}' disagrees with "
                    f"run split for family '{sfamily}'."
                )
            slabels = srow.get("labels", {})
            if slabels.get("failure_category") in {
                "rate_limit", "quota_exhausted", "invalid_key", "provider_outage",
                "network_failure", "timeout", "model_unavailable",
            } and not slabels.get("execution_success"):
                errors.append(f"{sid}: infrastructure step in step rows.")
            if not srow.get("query"):
                errors.append(f"{sid}: step row missing original query.")
    report_step_rows = step_row_count

    if not rows:
        warnings.append("Dataset contains no rows.")
    if manifest.get("coverage", {}).get("complete") is False:
        warnings.append("Dataset coverage is incomplete.")

    return {
        "ok": not errors,
        "dataset_dir": str(dataset_dir),
        "dataset_version": manifest.get("dataset_version"),
        "rows": len(rows),
        "step_rows": report_step_rows,
        "families": len(family_to_split),
        "splits": dict(split_counts),
        "errors": errors,
        "warnings": warnings,
        "manifest": manifest,
    }


def manifest_to_dict(result: DatasetBuildResult) -> dict[str, Any]:
    return asdict(result)
