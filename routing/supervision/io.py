"""YAML/JSONL helpers for the routing supervision pipeline."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml

from routing.supervision.types import CandidateConfig, TrainingCase


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TASKS_FILE = PROJECT_ROOT / "experiments" / "dev_tasks.yaml"
DEFAULT_FAMILIES_FILE = (
    PROJECT_ROOT / "experiments" / "supervision" / "scenario_families.yaml"
)
DEFAULT_CANDIDATES_FILE = (
    PROJECT_ROOT / "experiments" / "supervision" / "candidate_configs.yaml"
)
DEFAULT_MODELS_FILE = PROJECT_ROOT / "configs" / "models.yaml"
DEFAULT_RAW_RUNS_FILE = (
    PROJECT_ROOT / "experiments" / "supervision" / "raw_runs.jsonl"
)
DEFAULT_DATASETS_DIR = PROJECT_ROOT / "experiments" / "supervision" / "datasets"
DEFAULT_STEPS_FILE = (
    PROJECT_ROOT / "experiments" / "supervision" / "raw_steps.jsonl"
)
DEFAULT_OPS_LOG_FILE = (
    PROJECT_ROOT / "experiments" / "supervision" / "operational_log.jsonl"
)
DEFAULT_PRICING_FILE = PROJECT_ROOT / "configs" / "pricing.yaml"
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "experiments" / "supervision" / "reports"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def display_path(path: Path | str) -> str:
    path = Path(path)
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def load_yaml(path: Path | str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level.")
    return data


def _family_map(families_doc: dict[str, Any]) -> dict[str, str]:
    families = families_doc.get("families")
    if not isinstance(families, dict) or not families:
        raise ValueError("scenario families file must define a non-empty 'families' map.")

    case_to_family: dict[str, str] = {}
    for family, spec in families.items():
        if not isinstance(spec, dict):
            raise ValueError(f"Family '{family}' must be a mapping.")
        cases = spec.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError(f"Family '{family}' must list at least one case.")
        for case_id in cases:
            case_id = str(case_id)
            if case_id in case_to_family:
                raise ValueError(
                    f"Case '{case_id}' belongs to both "
                    f"'{case_to_family[case_id]}' and '{family}'."
                )
            case_to_family[case_id] = str(family)
    return case_to_family


def load_case_catalog(
    tasks_path: Path | str = DEFAULT_TASKS_FILE,
    families_path: Path | str = DEFAULT_FAMILIES_FILE,
    case_ids: Iterable[str] | None = None,
) -> list[TrainingCase]:
    """Load cases joined with their scenario family.

    ``case_ids`` selects a subset while preserving the order in the tasks file.
    """
    tasks_doc = load_yaml(tasks_path)
    tasks = tasks_doc.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError(f"{tasks_path}: expected a non-empty 'tasks' list.")

    case_to_family = _family_map(load_yaml(families_path))
    tasks_by_id = {str(task["id"]): task for task in tasks}

    unknown_family_cases = sorted(set(case_to_family) - set(tasks_by_id))
    if unknown_family_cases:
        raise ValueError(
            f"Scenario families reference unknown tasks: {unknown_family_cases}"
        )

    if case_ids is None:
        selected = list(tasks_by_id)
    else:
        requested = [str(case_id) for case_id in case_ids]
        unknown = sorted(set(requested) - set(tasks_by_id))
        if unknown:
            raise ValueError(f"Unknown case ids: {unknown}")
        selected_set = set(requested)
        selected = [case_id for case_id in tasks_by_id if case_id in selected_set]

    cases: list[TrainingCase] = []
    for case_id in selected:
        if case_id not in case_to_family:
            raise ValueError(
                f"Task '{case_id}' has no scenario family in {families_path}."
            )
        task = tasks_by_id[case_id]
        cases.append(
            TrainingCase(
                case_id=case_id,
                family=case_to_family[case_id],
                text=str(task["prompt"]).strip(),
                category=str(task.get("category", "business_research")),
                difficulty=str(task.get("difficulty", "medium")),
                source=str(task.get("source") or display_path(tasks_path)),
                scenario_type=str(task.get("scenario_type") or "single_shot"),
                expected_checks=tuple(str(c) for c in task.get("expected_checks") or ()),
                verify_contains=tuple(str(c) for c in task.get("verify_contains") or ()),
                workflow=task.get("workflow"),
                source_kind=str(task.get("source_kind") or "existing"),
            )
        )
    return cases


def load_candidate_configs(
    candidates_path: Path | str = DEFAULT_CANDIDATES_FILE,
    models_path: Path | str = DEFAULT_MODELS_FILE,
) -> list[CandidateConfig]:
    """Load the versioned candidate set and validate model aliases."""
    doc = load_yaml(candidates_path)
    configs = doc.get("configs")
    if not isinstance(configs, list) or not configs:
        raise ValueError(f"{candidates_path}: expected a non-empty 'configs' list.")

    models = load_yaml(models_path).get("models", {})
    candidate_version = str(doc.get("version", "candidate-v1"))

    result: list[CandidateConfig] = []
    seen: set[str] = set()
    for entry in configs:
        if not isinstance(entry, dict):
            raise ValueError(f"Each candidate config must be a mapping: {entry!r}")
        config_id = str(entry.get("config_id") or entry.get("id") or "")
        model_alias = str(entry.get("model_alias") or entry.get("model") or "")
        if not config_id or not model_alias:
            raise ValueError(f"Candidate config needs config_id and model_alias: {entry!r}")
        if config_id in seen:
            raise ValueError(f"Duplicate candidate config_id: {config_id}")
        if model_alias not in models:
            raise ValueError(
                f"Candidate '{config_id}' references unknown model alias "
                f"'{model_alias}'. Available: {sorted(models)}"
            )
        seen.add(config_id)
        model_entry = models.get(model_alias) or {}
        result.append(
            CandidateConfig(
                config_id=config_id,
                model_alias=model_alias,
                candidate_version=candidate_version,
                description=str(entry.get("description", "")),
                provider=str(entry.get("provider") or model_entry.get("provider") or ""),
                execution_pattern=str(
                    entry.get("execution_pattern") or model_entry.get("execution_pattern") or "single_call"
                ),
            )
        )
    return result


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as file:
        for line in file:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def append_jsonl(path: Path | str, record: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_jsonl(path: Path | str, rows: Iterable[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(canonical_json(row) + "\n")
    os.replace(tmp_path, path)


def write_json(path: Path | str, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, sort_keys=True)
        file.write("\n")
    os.replace(tmp_path, path)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str | None:
    path = Path(path)
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
