"""Normalise raw execution records into :class:`RunObservation` objects.

The project already contains historical benchmark/routing JSONL files with two
slightly different schemas. Supporting them matters for reproducibility: a new
supervision dataset can be rebuilt from the recorded evidence instead of only
from fresh API calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from routing.supervision.io import display_path, read_jsonl
from routing.supervision.types import RunObservation


def _first(record: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in record and record[name] is not None:
            return record[name]
    return None


def normalize_observation(
    record: dict[str, Any],
    source: str = "",
) -> RunObservation:
    """Convert a native or legacy JSONL row into a ``RunObservation``."""
    case_id = _first(record, "case_id", "task_id")
    config_id = _first(record, "config_id", "model_alias", "selected_model")
    if not case_id or not config_id:
        raise ValueError(
            "Observation is missing a case id or candidate config id: "
            f"{sorted(record)}"
        )

    status = str(record.get("status") or "failed").lower()
    if status not in {"success", "failed"}:
        status = "success" if status in {"ok", "passed"} else "failed"

    duration = _first(record, "duration_ms", "latency_ms")
    cost = _first(record, "cost_usd")
    timestamp = str(_first(record, "timestamp", "created_at") or "")

    return RunObservation(
        case_id=str(case_id),
        config_id=str(config_id),
        status=status,
        timestamp=timestamp,
        duration_ms=float(duration) if duration is not None else None,
        cost_usd=float(cost) if cost is not None else None,
        response=record.get("response"),
        error=record.get("error"),
        error_type=record.get("error_type"),
        evaluation=record.get("evaluation"),
        repeat_index=int(record.get("repeat_index") or 0),
        input_tokens=int(record.get("input_tokens") or 0),
        output_tokens=int(record.get("output_tokens") or 0),
        total_tokens=int(record.get("total_tokens") or 0),
        provider_latency_ms=(
            float(record["provider_latency_ms"])
            if record.get("provider_latency_ms") is not None
            else None
        ),
        requested_model=record.get("requested_model"),
        resolved_model=record.get("resolved_model"),
        run_batch_id=str(record.get("run_batch_id") or ""),
        source=str(record.get("source") or source),
        schema_version=str(record.get("schema_version") or ""),
    )


def load_observations(
    paths: Iterable[Path | str],
) -> list[RunObservation]:
    """Read and normalise every JSONL observation file in ``paths``."""
    observations: list[RunObservation] = []
    for path in paths:
        for index, record in enumerate(read_jsonl(path)):
            try:
                observation = normalize_observation(
                    record,
                    source=display_path(path),
                )
            except ValueError as error:
                raise ValueError(f"{path} row {index + 1}: {error}") from error
            # Keep file order for stable "latest row wins" tie-breaking.
            observations.append(observation)
    return observations


def dedupe_latest(
    observations: Iterable[RunObservation],
) -> list[RunObservation]:
    """Keep the latest observation for each ``(case, config, repeat)`` key.

    Timestamps are ISO-8601 strings, so lexical ordering is chronological. Ties
    fall back to the input order, keeping later files authoritative.
    """
    latest: dict[tuple[str, str, int], tuple[tuple[str, int], RunObservation]] = {}
    for index, observation in enumerate(observations):
        rank = (observation.timestamp or "", index)
        previous = latest.get(observation.key)
        if previous is None or rank > previous[0]:
            latest[observation.key] = (rank, observation)

    return [
        observation
        for _, observation in sorted(
            latest.values(),
            key=lambda item: (item[1].case_id, item[1].config_id, item[1].repeat_index),
        )
    ]


def filter_observations(
    observations: Iterable[RunObservation],
    *,
    case_ids: set[str] | None = None,
    config_ids: set[str] | None = None,
) -> list[RunObservation]:
    result: list[RunObservation] = []
    for observation in observations:
        if case_ids is not None and observation.case_id not in case_ids:
            continue
        if config_ids is not None and observation.config_id not in config_ids:
            continue
        result.append(observation)
    return result
