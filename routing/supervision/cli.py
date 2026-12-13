"""Command line interface for routing supervision."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from routing.supervision.io import (
    DEFAULT_CANDIDATES_FILE,
    DEFAULT_DATASETS_DIR,
    DEFAULT_FAMILIES_FILE,
    DEFAULT_MODELS_FILE,
    DEFAULT_RAW_RUNS_FILE,
    DEFAULT_TASKS_FILE,
    load_candidate_configs,
    load_case_catalog,
    load_yaml,
)
from routing.supervision.observations import (
    filter_observations,
    load_observations,
    normalize_observation,
)
from routing.supervision.pipeline import build_dataset, verify_dataset
from routing.supervision.runner import run_candidate_configs
from routing.supervision.types import StepObservation


def _split_csv(value: str | None) -> list[str] | None:
    if not value:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _load_cases(args: argparse.Namespace):
    return load_case_catalog(
        tasks_path=args.tasks,
        families_path=args.families,
        case_ids=_split_csv(args.cases),
    )


def _load_configs(args: argparse.Namespace):
    configs = load_candidate_configs(
        candidates_path=args.candidates,
        models_path=args.models,
    )
    wanted = _split_csv(args.configs)
    if wanted:
        known = {config.config_id for config in configs}
        unknown = sorted(set(wanted) - known)
        if unknown:
            raise SystemExit(
                f"Unknown candidate configs: {unknown}. Available: {sorted(known)}"
            )
        configs = [config for config in configs if config.config_id in set(wanted)]
    return configs


def cmd_run(args: argparse.Namespace) -> int:
    cases = _load_cases(args)
    if args.start:
        cases = cases[args.start:]
    if args.limit is not None:
        cases = cases[:args.limit]
    configs = _load_configs(args)

    result = run_candidate_configs(
        cases,
        configs,
        output_path=args.output,
        batch_id=args.batch_id,
        repeats=args.repeats,
        delay=args.delay,
        resume=not args.no_resume,
        timeout_s=args.timeout,
        ops_path=args.ops_output or None,
        steps_path=args.steps_output or None,
        spend_cap_usd=args.spend_cap_usd,
    )
    print(
        f"Batch {result['batch_id']}: "
        f"{result['attempted']} attempted, "
        f"{result['succeeded']} succeeded, "
        f"{result['failed']} failed "
        f"({result['genuine_failures']} genuine, "
        f"{result['infrastructure_failures']} infrastructure), "
        f"{result['skipped']} skipped, "
        f"{result['step_records']} step records, "
        f"measured spend ${result['measured_spend_usd']:.6f}"
    )
    print(f"Raw observations: {result['output_path']}")
    print(f"Operational log: {result['ops_path']}")
    print(f"Step records: {result['steps_path']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    observation_paths = _split_csv(args.observations) or [str(DEFAULT_RAW_RUNS_FILE)]
    all_observations = load_observations(observation_paths)

    if args.cases or getattr(args, "all_cases", False):
        cases = _load_cases(args)
    else:
        observed_case_ids = sorted({observation.case_id for observation in all_observations})
        cases = load_case_catalog(
            tasks_path=args.tasks,
            families_path=args.families,
            case_ids=observed_case_ids,
        )

    configs = _load_configs(args)
    if not args.configs:
        observed_config_ids = {observation.config_id for observation in all_observations}
        observed_configs = [
            config for config in configs
            if config.config_id in observed_config_ids
        ]
        if observed_configs:
            configs = observed_configs

    observations = filter_observations(
        all_observations,
        case_ids={case.case_id for case in cases},
        config_ids={config.config_id for config in configs},
    )

    locked = None
    if args.lock_splits_from:
        manifest = load_yaml(args.lock_splits_from)
        locked = manifest.get("split_policy", {}).get("family_assignments")

    models = load_yaml(args.models).get("models", {})
    expected_models = {
        config.config_id: models[config.model_alias]["model"]
        for config in configs
        if config.model_alias in models
    }

    offline_annotations = None
    historical_corrections = None
    if getattr(args, "offline_evaluate", False):
        from routing.supervision.evaluators import annotate_observations

        offline_annotations, historical_corrections = annotate_observations(
            observations, {c.case_id: c for c in cases})

    step_observations = None
    if args.steps:
        from routing.supervision.io import read_jsonl

        raw_steps = []
        for record in read_jsonl(args.steps):
            record = dict(record)
            record["depends_on"] = tuple(record.get("depends_on") or ())
            try:
                raw_steps.append(StepObservation(**{
                    k: v for k, v in record.items()
                    if k in StepObservation.__dataclass_fields__
                }))
            except Exception:
                continue
        step_observations = raw_steps

    result = build_dataset(
        cases,
        configs,
        observations,
        dataset_version=args.version,
        output_dir=args.output,
        observations_paths=observation_paths,
        catalog_sources=[args.tasks, args.families, args.candidates, args.models],
        seed=args.seed,
        require_complete=not args.allow_incomplete,
        locked_family_splits=locked,
        expected_models=expected_models,
        force=args.force,
        step_observations=step_observations,
        offline_annotations=offline_annotations,
        historical_corrections=historical_corrections,
    )

    manifest = result.manifest
    print(f"Dataset: {result.dataset_dir}")
    print(f"Version: {manifest['dataset_version']}")
    print(f"Rows: {manifest['counts']['rows']} | Cases: {manifest['counts']['cases']} "
          f"| Families: {manifest['counts']['families']} "
          f"| Configs: {manifest['counts']['configs']}")
    print(f"Coverage: {'complete' if manifest['coverage']['complete'] else 'incomplete'}")
    for split in ("train", "validation", "test"):
        info = manifest["splits"][split]
        print(
            f"  {split:10s} rows={info['rows']:3d} "
            f"cases={info['cases']:3d} families={len(info['families'])}"
        )
    print(f"Content sha256: {manifest['content_sha256']}")
    for warning in manifest.get("warnings", []):
        print(f"Warning: {warning}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Write the dataset quality / coverage / cost report (JSON + Markdown)."""
    from collections import Counter
    from pathlib import Path as _Path

    from routing.model_adapter import discover_key_counts
    from routing.supervision.costing import aggregate_costs
    from routing.supervision.io import read_jsonl as _read_jsonl, write_json

    dataset_dir = _Path(args.dataset)
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = _read_jsonl(dataset_dir / "rows.jsonl")
    step_rows: list[dict] = []
    if (dataset_dir / "step_rows.jsonl").exists():
        step_rows = _read_jsonl(dataset_dir / "step_rows.jsonl")

    ops_records: list[dict] = []
    if args.ops and _Path(args.ops).exists():
        ops_records = _read_jsonl(args.ops)

    run_records = [
        {
            "config_id": r.get("config_id"),
            "provider": r.get("provider"),
            "requested_model": r.get("provenance", {}).get("requested_model"),
            "resolved_model": r.get("provenance", {}).get("resolved_model"),
            "scenario_type": r.get("scenario_type"),
            "cost_usd": r.get("labels", {}).get("cost_usd"),
            "cost_status": r.get("labels", {}).get("cost_status"),
        }
        for r in rows
    ]
    step_records = [
        {
            "config_id": r.get("config_id"),
            "provider": r.get("provider"),
            "requested_model": r.get("provenance", {}).get("requested_model"),
            "resolved_model": r.get("provenance", {}).get("resolved_model"),
            "scenario_type": "multi_step",
            "cost_usd": r.get("labels", {}).get("cost_usd"),
            "cost_status": r.get("labels", {}).get("cost_status"),
            "run_complete": r.get("run_complete"),
        }
        for r in step_rows
    ]

    def _dist(key, source):
        return dict(sorted(Counter(str(r.get(key)) for r in source).items()))

    cases = manifest.get("cases", [])
    report = {
        "dataset_version": manifest.get("dataset_version"),
        "content_sha256": manifest.get("content_sha256"),
        "configured_key_counts": discover_key_counts(),
        "tasks": {
            "catalog_cases": manifest.get("counts", {}).get("catalog_cases"),
            "dataset_cases": manifest.get("counts", {}).get("cases"),
            "single_shot_catalog": sum(1 for c in cases if c.get("scenario_type") != "multi_step"),
            "multi_step_catalog": sum(1 for c in cases if c.get("scenario_type") == "multi_step"),
            "families": manifest.get("counts", {}).get("families"),
            "category_distribution": _dist("category", cases),
            "difficulty_distribution": _dist("difficulty", cases),
            "scenario_family_distribution": _dist("family", cases),
        },
        "run_level": {
            "records": len(rows),
            "validated_true": sum(1 for r in rows if r["labels"].get("validated_success") is True),
            "validated_false": sum(1 for r in rows if r["labels"].get("validated_success") is False),
            "validated_unknown": sum(1 for r in rows if r["labels"].get("validated_success") is None),
            "by_scenario_type": _dist("scenario_type", rows),
            "by_split": _dist("split", rows),
            "cost_status_counts": dict(sorted(Counter(
                str(r["labels"].get("cost_status")) for r in rows).items())),
        },
        "step_level": {
            "records": len(step_rows),
            "validated_true": sum(1 for r in step_rows if r["labels"].get("validated_success") is True),
            "validated_false": sum(1 for r in step_rows if r["labels"].get("validated_success") is False),
            "validated_unknown": sum(1 for r in step_rows if r["labels"].get("validated_success") is None),
            "complete_run_steps": sum(1 for r in step_rows if r.get("run_complete")),
            "partial_run_steps": sum(1 for r in step_rows if not r.get("run_complete")),
        },
        "coverage": manifest.get("coverage", {}),
        "offline_evaluation": manifest.get("offline_evaluators"),
        "historical_corrections": manifest.get("counts", {}).get(
            "historical_corrections"),
        "infrastructure": {
            "excluded_from_rows": manifest.get("counts", {}).get("infrastructure_excluded"),
            "by_category": manifest.get("counts", {}).get("infrastructure_by_category"),
            "operational_log_records": len(ops_records),
            "operational_by_category": dict(sorted(Counter(
                str(r.get("failure_category")) for r in ops_records).items())),
            "recovered": sum(
                1 for r in ops_records if r.get("recovery_status") == "recovered"),
            "unresolved": sum(
                1 for r in ops_records if r.get("recovery_status") != "recovered"),
        },
        "costs": aggregate_costs(run_records, step_records),
        "splits": manifest.get("splits", {}),
        "warnings": manifest.get("warnings", []),
    }

    out_dir = _Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name or manifest.get("dataset_version", "dataset")
    write_json(out_dir / f"{stem}-report.json", report)

    costs = report["costs"]["runs"]
    lines = [
        f"# Routing supervision quality & coverage report — {stem}",
        "",
        f"- Dataset version: `{report['dataset_version']}`",
        f"- Content SHA-256: `{report['content_sha256']}`",
        f"- Configured API keys per provider (counts only): {report['configured_key_counts']}",
        "",
        "## Tasks",
        "",
        f"- Catalog cases: {report['tasks']['catalog_cases']} "
        f"(single-shot {report['tasks']['single_shot_catalog']}, "
        f"multi-step {report['tasks']['multi_step_catalog']}), "
        f"in dataset: {report['tasks']['dataset_cases']}, "
        f"families: {report['tasks']['families']}",
        f"- Category distribution: {report['tasks']['category_distribution']}",
        f"- Difficulty distribution: {report['tasks']['difficulty_distribution']}",
        "",
        "## Records and labels",
        "",
        f"- Run-level records: {report['run_level']['records']} "
        f"(true {report['run_level']['validated_true']}, "
        f"false {report['run_level']['validated_false']}, "
        f"unknown {report['run_level']['validated_unknown']})",
        f"- Step-level records: {report['step_level']['records']} "
        f"(true {report['step_level']['validated_true']}, "
        f"false {report['step_level']['validated_false']}, "
        f"unknown {report['step_level']['validated_unknown']}; "
        f"complete-run steps {report['step_level']['complete_run_steps']}, "
        f"partial-run steps {report['step_level']['partial_run_steps']})",
        f"- By scenario type: {report['run_level']['by_scenario_type']}",
        f"- By split: {report['run_level']['by_split']}",
        "",
        "## Coverage",
        "",
        f"```json\n{json.dumps(report['coverage'], indent=2)}\n```",
        "",
        "## Infrastructure failures (excluded from ML labels)",
        "",
        f"- Excluded from run rows: {report['infrastructure']['excluded_from_rows']} "
        f"by category {report['infrastructure']['by_category']}",
        f"- Operational log records: {report['infrastructure']['operational_log_records']} "
        f"(recovered {report['infrastructure']['recovered']}, "
        f"unresolved {report['infrastructure']['unresolved']})",
        "",
        "## Offline evaluation (Phase B)",
        "",
        f"- Historical corrections: {report['historical_corrections']}",
        "- Evaluator registry: see report JSON `offline_evaluation` "
        "(tasks with status registered_no_observations had no historical "
        "observations to evaluate — e.g. T37; coverage, not omission)",
        "",
        "## Cost",
        "",
        f"- Run records: measured {costs['measured']}, estimated {costs['estimated']}, "
        f"unavailable {costs['unavailable']}; total known ${costs['total_known_cost_usd']}",
        f"- Average cost per run (known-cost records): {costs.get('average_known_cost_usd')}",
        f"- Per step (complete runs only): {report['costs']['steps_complete_runs_only']}",
        f"- Scope: {report['costs']['scope_note']}",
        "",
        "## Warnings",
        "",
    ]
    lines += [f"- {w}" for w in report["warnings"]] or ["- none"]
    (out_dir / f"{stem}-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Report: {out_dir / f'{stem}-report.md'}")
    print(f"Report JSON: {out_dir / f'{stem}-report.json'}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = verify_dataset(args.dataset)
    print(json.dumps(
        {key: value for key, value in report.items() if key != "manifest"},
        indent=2,
        ensure_ascii=False,
    ))
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build and verify the routing supervision dataset. "
            "Candidate configurations are the model tiers in configs/models.yaml."
        )
    )
    parser.add_argument("--tasks", default=str(DEFAULT_TASKS_FILE))
    parser.add_argument("--families", default=str(DEFAULT_FAMILIES_FILE))
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES_FILE))
    parser.add_argument("--models", default=str(DEFAULT_MODELS_FILE))

    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run",
        help="Run case x candidate configuration observations.",
    )
    run_parser.add_argument("--cases", default="", help="Comma-separated case ids.")
    run_parser.add_argument("--configs", default="", help="Comma-separated config ids.")
    run_parser.add_argument("--start", type=int, default=0)
    run_parser.add_argument("--limit", type=int, default=None)
    run_parser.add_argument("--repeats", type=int, default=1)
    run_parser.add_argument("--delay", type=float, default=2.0)
    run_parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Per-candidate wall-clock timeout in seconds (<=0 disables).",
    )
    run_parser.add_argument("--output", default=str(DEFAULT_RAW_RUNS_FILE))
    run_parser.add_argument("--ops-output", default="")
    run_parser.add_argument("--steps-output", default="")
    run_parser.add_argument("--spend-cap-usd", type=float, default=None,
                            help="Stop the batch cleanly once measured spend reaches this cap.")
    run_parser.add_argument("--batch-id", default="")
    run_parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Re-run pairs even when a successful observation already exists.",
    )
    run_parser.set_defaults(func=cmd_run)

    build_parser = subparsers.add_parser(
        "build",
        help="Build a versioned dataset from raw observations.",
    )
    build_parser.add_argument("--version", required=True)
    build_parser.add_argument(
        "--observations",
        default=str(DEFAULT_RAW_RUNS_FILE),
        help="Comma-separated JSONL observation files (native or legacy).",
    )
    build_parser.add_argument("--output", default=str(DEFAULT_DATASETS_DIR))
    build_parser.add_argument("--steps", default="",
                              help="Raw step-record JSONL (e.g. raw_steps.jsonl).")
    build_parser.add_argument("--offline-evaluate", action="store_true",
                              help="Apply deterministic offline evaluators (Phase B; train/validation rows only).")
    build_parser.add_argument("--all-cases", action="store_true",
                              help="Use the full case catalog for splits even if only some cases have runs.")
    build_parser.add_argument("--cases", default="", help="Comma-separated case ids.")
    build_parser.add_argument("--configs", default="", help="Comma-separated config ids.")
    build_parser.add_argument("--seed", type=int, default=20261128)
    build_parser.add_argument("--allow-incomplete", action="store_true")
    build_parser.add_argument(
        "--lock-splits-from",
        default="",
        help="Previous manifest.json whose family assignments must be reused.",
    )
    build_parser.add_argument("--force", action="store_true")
    build_parser.set_defaults(func=cmd_build)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Verify leakage, grouping and manifest integrity.",
    )
    verify_parser.add_argument("--dataset", required=True)
    verify_parser.set_defaults(func=cmd_verify)

    report_parser = subparsers.add_parser(
        "report",
        help="Write dataset quality/coverage/cost report from a built dataset.",
    )
    report_parser.add_argument("--dataset", required=True)
    report_parser.add_argument("--ops", default="",
                               help="Operational log JSONL (infrastructure attempts).")
    report_parser.add_argument("--out", default="experiments/supervision/reports",
                               help="Report output directory.")
    report_parser.add_argument("--name", default="")
    report_parser.set_defaults(func=cmd_report)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
