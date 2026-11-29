"""Generate a handoff summary from the routing comparison JSONL.

The summary is saved to ``experiments/routing_comparison_summary.md`` so the
results can be handed off without re-running any model calls.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from experiments.run_routing_benchmark import VALID_METHODS, load_tasks

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_FILE = PROJECT_ROOT / "experiments" / "routing_comparison_full.jsonl"
SUMMARY_FILE = PROJECT_ROOT / "experiments" / "routing_comparison_summary.md"
DEFAULT_SOURCE_NAME = "experiments/routing_comparison_full.jsonl"


def load_records(path: Path | str) -> list[dict]:
    """Read JSONL rows, skipping blank or malformed lines."""
    path = Path(path)
    records: list[dict] = []

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(record)

    return records


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def _short_error(error: object) -> str:
    text = " ".join(str(error or "unknown error").split())
    return text[:240] + ("..." if len(text) > 240 else "")


def _display_path(path: Path | str) -> str:
    path = Path(path)
    try:
        return str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def build_summary(
    records: list[dict],
    tasks: list[dict] | None = None,
    source_name: str = DEFAULT_SOURCE_NAME,
) -> str:
    """Build the Markdown report in memory so it can be tested offline."""
    if tasks is None:
        tasks = load_tasks()

    expected_task_ids = [str(task["id"]) for task in tasks]
    expected_task_set = set(expected_task_ids)
    expected_rows = len(expected_task_ids) * len(VALID_METHODS)
    successes = [r for r in records if r.get("status") == "success"]
    failures = [r for r in records if r.get("status") != "success"]

    method_counts = Counter(str(r.get("method", "unknown")) for r in records)
    ordered_methods = list(VALID_METHODS) + sorted(
        set(method_counts) - set(VALID_METHODS)
    )

    complete = (
        len(records) >= expected_rows
        and all(
            len({
                str(r.get("task_id"))
                for r in records
                if r.get("method") == method
                and str(r.get("task_id")) in expected_task_set
            }) == len(expected_task_set)
            for method in VALID_METHODS
        )
    )
    status = "COMPLETE" if complete else "INCOMPLETE RUN"

    lines = [
        "# Routing comparison summary",
        "",
        f"Generated from `{source_name}`.",
        "",
        "## Overall",
        "",
        f"- Status: **{status}**",
        f"- Source rows: **{len(records)}** "
        f"({len(successes)} success, {len(failures)} failed)",
        f"- Expected rows for a complete run: **{expected_rows}** "
        f"({len(expected_task_ids)} tasks x {len(VALID_METHODS)} methods)",
        "- Averages and cost are computed from successful rows only; "
        "failures are listed separately.",
        "",
        "## Per-method results",
        "",
        "| Method | Rows | Unique tasks | Success rate | Avg latency (ms) "
        "| Avg tokens | Cost (USD) | Failures |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for method in ordered_methods:
        subset = [r for r in records if r.get("method") == method]
        method_successes = [r for r in subset if r.get("status") == "success"]
        method_failures = [r for r in subset if r.get("status") != "success"]
        unique_tasks = len({str(r.get("task_id")) for r in subset})
        success_rate = (
            f"{len(method_successes)}/{len(subset)} "
            f"({len(method_successes) / len(subset) * 100:.1f}%)"
            if subset else "0/0 (0.0%)"
        )
        avg_latency = _mean([
            float(r.get("latency_ms") or 0.0) for r in method_successes
        ])
        avg_tokens = _mean([
            float(r.get("total_tokens") or 0.0) for r in method_successes
        ])
        cost = sum(float(r.get("cost_usd") or 0.0) for r in method_successes)

        lines.append(
            f"| {method} | {len(subset)} | {unique_tasks} | {success_rate} "
            f"| {avg_latency:.2f} | {avg_tokens:.2f} | {cost:.4f} "
            f"| {len(method_failures)} |"
        )

    if not complete:
        lines.extend(["", "## Incomplete run details", ""])
        for method in VALID_METHODS:
            present = {
                str(r.get("task_id"))
                for r in records
                if r.get("method") == method
            }
            missing = [
                task_id for task_id in expected_task_ids
                if task_id not in present
            ]
            lines.append(
                f"- `{method}`: {len(present)}/{len(expected_task_ids)} "
                f"unique task rows present"
                + (f"; missing {len(missing)}: {', '.join(missing[:8])}"
                   + (" ..." if len(missing) > 8 else "")
                   if missing else "")
            )

    if failures:
        lines.extend(["", "## Failures", ""])
        for record in failures:
            lines.append(
                f"- `{record.get('method')}` / `{record.get('task_id')}` "
                f"on `{record.get('selected_model') or 'unknown'}`: "
                f"{_short_error(record.get('error'))}"
            )

    lines.extend([
        "",
        "## Known limitation",
        "",
        "- Rule-based routing maps task difficulty (`easy`/`medium`/`hard`) "
        "directly to risk (`low`/`medium`/`high`) via `DIFFICULTY_TO_RISK` "
        "in `experiments/run_routing_benchmark.py`. This proxy is "
        "intentionally unchanged and may not reflect true task risk.",
        "",
    ])

    return "\n".join(lines)


def write_summary(
    records: list[dict],
    output_path: Path | str = SUMMARY_FILE,
    tasks: list[dict] | None = None,
    source_name: str = DEFAULT_SOURCE_NAME,
) -> Path:
    """Write the summary Markdown file and return its path."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        build_summary(records, tasks=tasks, source_name=source_name),
        encoding="utf-8",
    )
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the Member 6 routing comparison summary."
    )
    parser.add_argument(
        "--input",
        default=str(RESULTS_FILE),
        help="JSONL results file (default: experiments/routing_comparison_full.jsonl).",
    )
    parser.add_argument(
        "--output",
        default=str(SUMMARY_FILE),
        help="Markdown output file (default: experiments/routing_comparison_summary.md).",
    )
    args = parser.parse_args()

    records = load_records(args.input)
    output_path = write_summary(
        records,
        output_path=args.output,
        source_name=_display_path(args.input),
    )
    print(f"Summary written to: {output_path}")


if __name__ == "__main__":
    main()
