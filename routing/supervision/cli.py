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
from routing.supervision.observations import filter_observations, load_observations
from routing.supervision.pipeline import build_dataset, verify_dataset
from routing.supervision.runner import run_candidate_configs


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
    )
    print(
        f"Batch {result['batch_id']}: "
        f"{result['attempted']} attempted, "
        f"{result['succeeded']} succeeded, "
        f"{result['failed']} failed, "
        f"{result['skipped']} skipped"
    )
    print(f"Raw observations: {result['output_path']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    observation_paths = _split_csv(args.observations) or [str(DEFAULT_RAW_RUNS_FILE)]
    all_observations = load_observations(observation_paths)

    if args.cases:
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

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
