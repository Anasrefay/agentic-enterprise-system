import json

import pytest

from routing.supervision.io import (
    DEFAULT_FAMILIES_FILE,
    DEFAULT_MODELS_FILE,
    DEFAULT_TASKS_FILE,
    load_candidate_configs,
    load_case_catalog,
    load_yaml,
)
from routing.supervision.observations import (
    dedupe_latest,
    load_observations,
    normalize_observation,
)
from routing.supervision.types import RunObservation


def test_every_task_has_exactly_one_scenario_family():
    tasks_doc = load_yaml(DEFAULT_TASKS_FILE)
    families_doc = load_yaml(DEFAULT_FAMILIES_FILE)
    tasks = {str(task["id"]) for task in tasks_doc["tasks"]}

    family_cases = [
        str(case_id)
        for spec in families_doc["families"].values()
        for case_id in spec["cases"]
    ]

    assert len(family_cases) == len(set(family_cases))
    assert set(family_cases) == tasks


def test_case_catalog_joins_family_and_source_metadata():
    cases = load_case_catalog(case_ids=["T02", "T03"])

    assert [case.case_id for case in cases] == ["T02", "T03"]
    assert all(case.family for case in cases)
    assert all(case.source.endswith("dev_tasks.yaml") for case in cases)
    assert cases[0].text.startswith("A small coffee shop")


def test_candidate_configs_resolve_against_models_yaml():
    configs = load_candidate_configs()
    models = load_yaml(DEFAULT_MODELS_FILE)["models"]

    assert [config.config_id for config in configs] == ["low", "medium", "high"]
    assert all(config.model_alias in models for config in configs)
    assert len({config.config_id for config in configs}) == len(configs)


def test_unknown_case_is_rejected():
    with pytest.raises(ValueError, match="Unknown case ids"):
        load_case_catalog(case_ids=["does-not-exist"])


def test_normalize_legacy_benchmark_record():
    observation = normalize_observation({
        "task_id": "T01",
        "model_alias": "low",
        "status": "success",
        "latency_ms": 123.0,
        "cost_usd": 0.0,
        "response": "ok",
        "timestamp": "2026-01-01T00:00:00+00:00",
    }, source="legacy.jsonl")

    assert observation.case_id == "T01"
    assert observation.config_id == "low"
    assert observation.duration_ms == 123.0
    assert observation.source == "legacy.jsonl"


def test_normalize_legacy_routing_record_failure_with_duration():
    observation = normalize_observation({
        "task_id": "T20",
        "selected_model": "high",
        "status": "failed",
        "latency_ms": 3329.06,
        "error": "rate limited",
        "timestamp": "2026-01-01T00:00:00+00:00",
    })

    assert observation.config_id == "high"
    assert observation.status == "failed"
    assert observation.duration_ms == 3329.06
    assert observation.error == "rate limited"


def test_dedupe_latest_keeps_newest_per_key_and_all_repeats():
    older = RunObservation(
        case_id="C1", config_id="low", status="failed",
        timestamp="2026-01-01T00:00:00+00:00", duration_ms=10.0,
    )
    newer = RunObservation(
        case_id="C1", config_id="low", status="success",
        timestamp="2026-01-02T00:00:00+00:00", duration_ms=20.0,
    )
    repeat = RunObservation(
        case_id="C1", config_id="low", status="success",
        timestamp="2026-01-01T00:00:00+00:00", duration_ms=30.0,
        repeat_index=1,
    )

    result = dedupe_latest([older, newer, repeat])

    assert len(result) == 2
    by_repeat = {observation.repeat_index: observation for observation in result}
    assert by_repeat[0].status == "success"
    assert by_repeat[0].duration_ms == 20.0
    assert by_repeat[1].duration_ms == 30.0


def test_load_observations_reads_jsonl(tmp_path):
    path = tmp_path / "obs.jsonl"
    path.write_text(json.dumps({
        "task_id": "T01",
        "model_alias": "medium",
        "status": "success",
        "latency_ms": 1.0,
    }) + "\n", encoding="utf-8")

    observations = load_observations([path])

    assert len(observations) == 1
    assert observations[0].config_id == "medium"
