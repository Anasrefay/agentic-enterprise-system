import json

import pytest

from routing.supervision.dataset import available_splits, load_dataset_view
from routing.supervision.io import (
    DEFAULT_FAMILIES_FILE,
    DEFAULT_TASKS_FILE,
    load_case_catalog,
    load_candidate_configs,
    load_yaml,
    read_jsonl,
    sha256_file,
    write_json,
    write_jsonl,
)
from routing.supervision.observations import load_observations
from routing.supervision.pipeline import (
    DatasetBuildError,
    build_dataset,
    load_dataset_rows,
    verify_dataset,
)
from routing.supervision.types import RunObservation


CASE_IDS = ["T02", "T03", "T05", "T06", "T09", "T12"]


def make_cases(case_ids=CASE_IDS):
    return load_case_catalog(case_ids=case_ids)


def all_configs():
    return load_candidate_configs()


def configs_subset(ids=("low", "medium", "high")):
    return [
        config for config in all_configs()
        if config.config_id in set(ids)
    ]


def make_observations(cases, configs, *, fail_every=0):
    observations = []
    for index, case in enumerate(cases):
        for config in configs:
            failed = fail_every and index % fail_every == 0
            observations.append(RunObservation(
                case_id=case.case_id,
                config_id=config.config_id,
                status="failed" if failed else "success",
                timestamp=f"2026-12-11T00:00:{index:02d}+00:00",
                duration_ms=100.0 + index + 0.5,
                cost_usd=None if failed else 0.0,
                response=None if failed else f"answer for {case.case_id}",
                error="workflow execution failed: invalid tool arguments" if failed else None,
                error_type="RuntimeError" if failed else None,
                evaluation="not_evaluated",
            ))
    return observations


def build(tmp_path, **overrides):
    cases = overrides.pop("cases", make_cases())
    configs = overrides.pop("configs", all_configs())
    fail_every = overrides.pop("fail_every", 0)
    observations = overrides.pop(
        "observations",
        make_observations(cases, configs, fail_every=fail_every),
    )
    return build_dataset(
        cases,
        configs,
        observations,
        dataset_version=overrides.pop("version", "test-v1"),
        output_dir=tmp_path,
        created_at="2026-12-11T00:00:00+00:00",
        **overrides,
    )


def test_complete_matrix_builds_versioned_rows_and_manifest(tmp_path):
    result = build(tmp_path, fail_every=3)
    manifest = result.manifest

    assert manifest["counts"]["rows"] == len(CASE_IDS) * 3
    assert manifest["counts"]["cases"] == len(CASE_IDS)
    assert manifest["counts"]["families"] == len(CASE_IDS)
    assert manifest["coverage"]["complete"] is True
    assert manifest["counts"]["failures"] == 6

    rows = load_dataset_rows(result.dataset_dir)
    assert len(rows) == len(CASE_IDS) * 3
    assert {row["split"] for row in rows} == {"train", "validation", "test"}

    # One family per split assignment: no family crosses a split.
    family_splits = {}
    for row in rows:
        family_splits.setdefault(row["family"], set()).add(row["split"])
    assert all(len(splits) == 1 for splits in family_splits.values())

    # Features are decision-time only; labels contain the outcome.
    assert "expected_checks" not in rows[0]["features"]
    assert "selected_model" not in rows[0]["features"]
    assert "response" not in rows[0]
    assert "validated_success" in rows[0]["labels"]
    assert rows[0]["labels"]["duration_ms"] is not None


def test_build_rejects_missing_case_config_pairs(tmp_path):
    cases = make_cases()
    configs = all_configs()
    observations = make_observations(cases, configs)
    observations = [
        observation for observation in observations
        if not (
            observation.case_id == "T02"
            and observation.config_id == "high"
        )
    ]

    with pytest.raises(DatasetBuildError, match="Missing 1 case/config"):
        build(tmp_path, observations=observations)


def test_incomplete_build_is_allowed_but_warned(tmp_path):
    cases = make_cases()
    configs = all_configs()
    observations = make_observations(cases, configs[1:])

    result = build(
        tmp_path,
        observations=observations,
        require_complete=False,
    )

    assert result.manifest["coverage"]["complete"] is False
    assert result.manifest["splits"]
    assert any("Incomplete coverage" in warning for warning in result.manifest["warnings"])


def test_rebuilding_the_same_version_requires_force(tmp_path):
    build(tmp_path)

    with pytest.raises(DatasetBuildError, match="already exists"):
        build(tmp_path)

    rebuilt = build(tmp_path, force=True)
    assert rebuilt.manifest["dataset_version"] == "test-v1"


def test_legacy_observations_are_imported_and_labelled(tmp_path):
    cases = make_cases(["T02", "T03"])
    configs = configs_subset(("low", "medium"))
    path = tmp_path / "legacy.jsonl"
    rows = []
    for index, case in enumerate(cases):
        for config in configs:
            failed = case.case_id == "T03" and config.config_id == "medium"
            rows.append({
                "task_id": case.case_id,
                "selected_model": config.config_id,
                "status": "failed" if failed else "success",
                "latency_ms": 500.0,
                "cost_usd": None if failed else 0.0,
                "response": None if failed else "legacy answer",
                "error": "business logic failure: refund not eligible" if failed else None,
                "timestamp": f"2026-01-01T00:00:0{index}+00:00",
                "evaluation": "pending",
            })
    write_jsonl(path, rows)

    result = build(
        tmp_path,
        cases=cases,
        configs=configs,
        observations=load_observations([path]),
        observations_paths=[path],
        require_complete=True,
    )

    dataset_rows = load_dataset_rows(result.dataset_dir)
    failed_row = next(
        row for row in dataset_rows
        if row["case_id"] == "T03" and row["config_id"] == "medium"
    )
    assert failed_row["labels"]["validated_success"] is False
    assert failed_row["labels"]["duration_ms"] == 500.0
    assert failed_row["labels"]["cost_known"] is False
    assert result.manifest["sources"][0]["sha256"] == sha256_file(path)


def test_verify_detects_a_family_spanning_splits(tmp_path):
    result = build(tmp_path)
    rows = load_dataset_rows(result.dataset_dir)
    rows[1]["split"] = "test" if rows[1]["split"] != "test" else "train"
    rows_path = tmp_path / "test-v1" / "rows.jsonl"
    manifest_path = tmp_path / "test-v1" / "manifest.json"
    write_jsonl(rows_path, rows)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["content_sha256"] = sha256_file(rows_path)
    write_json(manifest_path, manifest)

    report = verify_dataset(tmp_path / "test-v1")

    assert report["ok"] is False
    assert any("spans multiple splits" in error for error in report["errors"])


def test_verify_detects_feature_leakage(tmp_path):
    result = build(tmp_path)
    rows = load_dataset_rows(result.dataset_dir)
    rows[0]["features"]["selected_model"] = "high"
    rows_path = tmp_path / "test-v1" / "rows.jsonl"
    manifest_path = tmp_path / "test-v1" / "manifest.json"
    write_jsonl(rows_path, rows)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["content_sha256"] = sha256_file(rows_path)
    write_json(manifest_path, manifest)

    report = verify_dataset(tmp_path / "test-v1")

    assert report["ok"] is False
    assert any("forbidden features" in error for error in report["errors"])


def test_manifest_records_split_policy_and_candidate_version(tmp_path):
    result = build(tmp_path)
    manifest = result.manifest

    assert manifest["split_policy"]["type"] == "grouped_by_scenario_family"
    assert manifest["split_policy"]["seed"] == 20261128
    assert set(manifest["split_policy"]["family_assignments"]) == set(
        case.family for case in make_cases()
    )
    assert manifest["candidate_configs"][0]["candidate_version"] == "candidates-v1"
    assert manifest["feature_schema_version"]
    assert manifest["label_policy_version"]


def test_manifest_hashes_catalog_sources(tmp_path):
    result = build(
        tmp_path,
        catalog_sources=[DEFAULT_TASKS_FILE, DEFAULT_FAMILIES_FILE],
    )

    assert [entry["path"] for entry in result.manifest["catalog_sources"]] == [
        "experiments/dev_tasks.yaml",
        "experiments/supervision/scenario_families.yaml",
    ]
    assert all(
        entry["sha256"] for entry in result.manifest["catalog_sources"]
    )


def test_dataset_view_exposes_arrays_and_group_values(tmp_path):
    result = build(tmp_path)

    view = load_dataset_view(result.dataset_dir)
    assert len(view) == len(CASE_IDS) * 3
    assert len(view.X[0]) == len(view.feature_names)
    assert len(view.validated_success) == len(view)
    assert len(view.families) == len(view)
    assert set(available_splits(result.dataset_dir)) == {
        "train", "validation", "test"
    }

    train = load_dataset_view(result.dataset_dir, split="train")
    assert len(train) > 0
    assert all(row["split"] == "train" for row in train.rows)


def test_model_version_mismatch_is_reported(tmp_path):
    cases = make_cases(["T02", "T03"])
    configs = configs_subset(("low",))
    observations = make_observations(cases, configs)
    mismatched = []
    for observation in observations:
        data = observation.to_dict()
        data.pop("key", None)
        data["requested_model"] = "provider/old-model"
        mismatched.append(RunObservation(**data))

    result = build(
        tmp_path,
        cases=cases,
        configs=configs,
        observations=mismatched,
        expected_models={"low": "provider/new-model"},
    )

    assert result.manifest["model_mismatches"]
    assert any(
        "no longer matches" in warning
        for warning in result.manifest["warnings"]
    )


