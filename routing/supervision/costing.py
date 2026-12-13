"""Cost aggregation over supervision records.

Aggregation rules (no double counting):
* run-level costs are the source for run/candidate/family/config totals --
  a multi-step run's cost is the sum of its step call costs, recorded once
  on the run observation;
* step-level records are only used for per-step averages over complete runs;
* a missing cost is ``None`` with an explicit status, never treated as 0 in
  counts (totals state how many records were missing/unavailable).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

from routing.pricing import estimate_cost  # re-exported convenience

__all__ = ["estimate_cost", "aggregate_costs", "summarize_records"]


def _new_bucket() -> dict[str, Any]:
    return {
        "records": 0,
        "measured": 0,
        "estimated": 0,
        "unavailable": 0,
        "total_cost_usd": 0.0,
        "total_known_cost_usd": 0.0,
    }


def summarize_records(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate cost fields from run- or step-level dict records."""
    bucket = _new_bucket()
    for record in records:
        bucket["records"] += 1
        status = str(record.get("cost_status") or (
            "measured" if record.get("cost_usd") is not None else "unavailable"
        ))
        if status not in {"measured", "estimated", "unavailable", "partial"}:
            status = "unavailable"
        cost = record.get("cost_usd")
        if cost is None:
            bucket["unavailable"] += 1
        else:
            bucket[status if status != "partial" else "estimated"] += 1
            bucket["total_cost_usd"] += float(cost)
            bucket["total_known_cost_usd"] += float(cost)
    bucket["total_cost_usd"] = round(bucket["total_cost_usd"], 10)
    bucket["total_known_cost_usd"] = round(bucket["total_known_cost_usd"], 10)
    bucket["average_cost_usd"] = (
        round(bucket["total_known_cost_usd"] / bucket["records"], 10)
        if bucket["records"] else None
    )
    bucket["average_known_cost_usd"] = (
        round(
            bucket["total_known_cost_usd"]
            / max(1, bucket["records"] - bucket["unavailable"]),
            10,
        )
        if bucket["records"] - bucket["unavailable"] > 0 else None
    )
    return bucket


def aggregate_costs(
    run_records: Iterable[Mapping[str, Any]],
    step_records: Iterable[Mapping[str, Any]] = (),
    *,
    include_steps_in_run_totals: bool = False,
) -> dict[str, Any]:
    """Build the cost report. Runs are authoritative; steps are separate.

    ``include_steps_in_run_totals`` must stay False (step costs are already
    summed into their run record); the flag exists to make the no-double-
    counting rule explicit at call sites and in tests.
    """
    runs = list(run_records)
    steps = list(step_records)
    if include_steps_in_run_totals:
        raise ValueError(
            "Step costs are already included in run costs; aggregating both "
            "would double-count."
        )

    by_config: dict[str, dict[str, Any]] = defaultdict(_new_bucket)
    by_provider_model: dict[str, dict[str, Any]] = defaultdict(_new_bucket)
    by_scenario: dict[str, dict[str, Any]] = defaultdict(_new_bucket)
    for record in runs:
        for groups, key in (
            (by_config, str(record.get("config_id") or "unknown")),
            (by_provider_model, str(
                record.get("resolved_model") or record.get("requested_model")
                or record.get("provider") or "unknown")),
            (by_scenario, str(record.get("scenario_type") or "single_shot")),
        ):
            one = summarize_records([record])
            bucket = groups[key]
            for field in ("records", "measured", "estimated", "unavailable"):
                bucket[field] += one[field]
            bucket["total_cost_usd"] += one["total_known_cost_usd"]
            bucket["total_known_cost_usd"] += one["total_known_cost_usd"]

    complete_steps = [s for s in steps if s.get("run_complete")]
    return {
        "scope_note": (
            "Run totals include every LLM call made for the run (executor "
            "steps for multi-step runs; planner/router/verifier calls only "
            "if they produced their own ModelResponse in the record). "
            "Step records are reported separately and never added to run "
            "totals."
        ),
        "runs": summarize_records(runs),
        "steps_all": summarize_records(steps),
        "steps_complete_runs_only": summarize_records(complete_steps),
        "by_candidate_config": {k: _finish(v) for k, v in sorted(by_config.items())},
        "by_provider_model": {k: _finish(v) for k, v in sorted(by_provider_model.items())},
        "by_scenario_type": {k: _finish(v) for k, v in sorted(by_scenario.items())},
    }


def _finish(bucket: dict[str, Any]) -> dict[str, Any]:
    bucket = dict(bucket)
    bucket["total_cost_usd"] = round(bucket["total_cost_usd"], 10)
    bucket["total_known_cost_usd"] = round(bucket["total_known_cost_usd"], 10)
    known = bucket["records"] - bucket["unavailable"]
    bucket["average_cost_usd"] = (
        round(bucket["total_known_cost_usd"] / bucket["records"], 10)
        if bucket["records"] else None
    )
    bucket["average_known_cost_usd"] = (
        round(bucket["total_known_cost_usd"] / known, 10) if known > 0 else None
    )
    return bucket
