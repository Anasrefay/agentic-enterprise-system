"""CLI for the offline LangGraph + DAG workflow orchestrator.

Usage examples:
  python -m orchestration.cli.main --list
  python -m orchestration.cli.main --case SA-01
  python -m orchestration.cli.main --all
  python -m orchestration.cli.main graph
  python -m orchestration.cli.main graph --format mermaid
  python -m orchestration.cli.main graph --case SA-01
  python -m orchestration.cli.main graph --output graph.md
  python -m orchestration.cli.main graph --all --output graph.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from orchestration.workflow import WorkflowOrchestrator, get_case, list_cases
from orchestration.workflow.graph import WorkflowRunResult


def _print_table(results: Iterable[WorkflowRunResult]) -> int:
    rows = list(results)
    headers = ["CASE", "PATTERN", "STATUS", "REASON"]
    data = [[r.case_id, r.pattern, r.status, r.reason] for r in rows]
    widths = [len(h) for h in headers]
    for row in data:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(row: list[str]) -> str:
        return " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))

    sep = "-+-".join("-" * w for w in widths)
    print(fmt(headers))
    print(sep)
    for row in data:
        print(fmt(row))
    completed = sum(1 for r in rows if r.status == "completed")
    blocked = sum(1 for r in rows if r.status == "blocked")
    failed = sum(1 for r in rows if r.status == "failed")
    print(sep)
    print(f"Total: {len(rows)} | completed: {completed} | blocked: {blocked} | failed: {failed}")
    return 0


def _print_json(results: Iterable[WorkflowRunResult]) -> int:
    payload = [r.to_dict() for r in results]
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run offline workflow orchestration development cases.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="Run all development cases (default).")
    group.add_argument("--case", metavar="CASE_ID", help="Run a single case by ID (e.g. SA-01).")
    group.add_argument("--list", action="store_true", help="List available cases.")
    parser.add_argument("--json", action="store_true", help="Output results as JSON.")
    return parser


def _build_graph_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m orchestration.cli.main graph",
        description="Show workflow graph and/or case DAG structure.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--case", metavar="CASE_ID", help="Print main workflow graph + DAG for a specific case (terminal only unless --output is passed).")
    group.add_argument("--all", action="store_true", help="Include all cases in output (default for --output).")
    parser.add_argument("--format", choices=["ascii", "mermaid"], default="ascii", help="Output format for terminal output (default: ascii).")
    parser.add_argument("--output", metavar="PATH", help="Write ONE Markdown/Mermaid file to this exact path (default name suggestion: graph.md).")
    return parser


_STATUS_COLORS = {
    "completed": "#c8f7c5",
    "blocked": "#ffe7a3",
    "failed": "#f7c5c5",
    "pending": "#e6e6e6",
}


def _node_statuses_from_run(run: WorkflowRunResult | None, node_ids: list[str]) -> dict[str, str]:
    if run is None:
        return {nid: "pending" for nid in node_ids}
    out: dict[str, str] = {}
    for nid in node_ids:
        status = run.node_statuses.get(nid, "pending")
        out[nid] = status if status in {"completed", "blocked", "failed"} else "pending"
    return out


def _render_case_dag_text(case: Any, plan: Any, dag: Any, run: WorkflowRunResult | None = None) -> str:
    layers = dag.layers()
    node_statuses = _node_statuses_from_run(run, [n.node_id for n in plan.nodes])
    lines: list[str] = []
    lines.append(f"Case: {case.case_id}")
    lines.append(f"Pattern: {case.pattern}")
    lines.append(f"Expected status: {case.expected_status}")
    lines.append(f"Goal: {case.goal}")
    lines.append("Execution layers (nodes in the same layer can run in parallel):")
    for i, layer in enumerate(layers, start=1):
        marker = "parallel" if len(layer) > 1 else "single"
        annotated = [f"{nid} ({node_statuses.get(nid, 'pending')})" for nid in layer]
        lines.append(f"  {i}. [{marker}] {', '.join(annotated)}")
    lines.append("Dependencies:")
    for node in plan.nodes:
        deps = ", ".join(node.depends_on) if node.depends_on else "(none)"
        lines.append(f"  - {node.node_id} ({node_statuses.get(node.node_id, 'pending')}) <- {deps}")
    if run is not None:
        lines.append(f"Observed status: {run.status}")
        lines.append(f"Observed reason: {run.reason}")
    else:
        lines.append("Observed status: (not executed)")
    return "\n".join(lines)


def _render_case_dag_mermaid(case: Any, plan: Any, dag: Any, run: WorkflowRunResult | None = None) -> str:
    layers = dag.layers()
    parallel_nodes = {node_id for layer in layers for node_id in layer if len(layer) > 1}
    node_statuses = _node_statuses_from_run(run, [n.node_id for n in plan.nodes])
    lines: list[str] = ["graph TD"]
    lines.append(f"  %% Case: {case.case_id} | Pattern: {case.pattern} | Expected: {case.expected_status}")
    for node in plan.nodes:
        status = node_statuses.get(node.node_id, "pending")
        label = node.node_id
        if node.node_id in parallel_nodes:
            label = f"{node.node_id} [parallel]"
        label = f"{label}\\n({status})"
        lines.append(f'  {node.node_id}["{label}"]')
    for node in plan.nodes:
        for dep in node.depends_on:
            lines.append(f"  {dep} --> {node.node_id}")
    for node in plan.nodes:
        status = node_statuses.get(node.node_id, "pending")
        color = _STATUS_COLORS.get(status, _STATUS_COLORS["pending"])
        lines.append(f"  style {node.node_id} fill:{color},stroke:#333,stroke-width:1px")
    return "\n".join(lines)


def _get_case_plan_and_dag(case: Any):
    from orchestration.scheduler.dag import DAG
    from orchestration.workflow.planner import StructuredPlanner

    plan = StructuredPlanner().build(case.pattern, goal=case.goal, context=case.context)
    dag = DAG(plan.nodes)
    return plan, dag


def _workflow_mermaid(orchestrator: WorkflowOrchestrator) -> str:
    return orchestrator.get_langgraph().get_graph().draw_mermaid()


def _workflow_ascii(orchestrator: WorkflowOrchestrator) -> str:
    return orchestrator.get_langgraph().get_graph().draw_ascii()


def _md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _collect_case_sections(orchestrator: WorkflowOrchestrator, cases: list[Any]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for case in cases:
        section: dict[str, Any] = {"case": case, "error": None, "plan": None, "dag": None, "run": None}
        try:
            section["run"] = orchestrator.run_case(case)
        except Exception as exc:
            section["error"] = f"Execution error: {type(exc).__name__}: {exc}"
        try:
            section["plan"], section["dag"] = _get_case_plan_and_dag(case)
        except Exception as exc:
            # Keep main graph / other cases; show clear error note for this case.
            section["error"] = f"Invalid plan for case '{case.case_id}': {type(exc).__name__}: {exc}"
        sections.append(section)
    return sections


def _render_combined_markdown(main_mermaid: str, sections: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    parts.append("# Workflow Graph Documentation")
    parts.append("")
    parts.append("This file contains the main LangGraph workflow and all case DAGs (offline, deterministic).")
    parts.append("")
    parts.append("## Case Summary")
    parts.append("")
    parts.append("| Case | Route/Pattern | Expected Status | Observed Status | Reason |")
    parts.append("|---|---|---|---|---|")
    for s in sections:
        case = s["case"]
        observed = s["run"].status if s["run"] is not None else "not_executed"
        reason = s["run"].reason if s["run"] is not None else (s["error"] or "")
        parts.append(
            f"| {_md_escape(case.case_id)} | {_md_escape(case.pattern)} | {_md_escape(case.expected_status)} | {_md_escape(observed)} | {_md_escape(reason)} |"
        )
    parts.append("")
    parts.append("## Main LangGraph Workflow")
    parts.append("")
    parts.append("```mermaid")
    parts.append(main_mermaid.rstrip())
    parts.append("```")
    for s in sections:
        case = s["case"]
        observed = s["run"].status if s["run"] is not None else "not_executed"
        parts.append("")
        parts.append(f"## Case {case.case_id} - {case.pattern} ({observed})")
        parts.append("")
        parts.append(f"- Route/pattern: `{case.pattern}`")
        parts.append(f"- Expected final status: `{case.expected_status}`")
        parts.append(f"- Observed final status: `{observed}`")
        if s["run"] is not None:
            parts.append(f"- Reason: {s['run'].reason}")
        if s["error"]:
            parts.append("")
            parts.append(f"**Error (case plan/graph unavailable):** {s['error']}")
            parts.append("")
            parts.append("_Main workflow graph is shown above._")
            continue
        parts.append("")
        parts.append("```mermaid")
        parts.append(_render_case_dag_mermaid(case, s["plan"], s["dag"], s["run"]).rstrip())
        parts.append("```")
    return "\n".join(parts) + "\n"


def _main_graph(argv: list[str]) -> int:
    parser = _build_graph_parser()
    args = parser.parse_args(argv)

    try:
        orchestrator = WorkflowOrchestrator()
    except Exception as exc:
        print(f"Failed to build workflow graph: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    # No case/all and no output: print only main graph.
    if not args.case and not args.all and not args.output:
        use_mermaid = args.format == "mermaid"
        try:
            content = _workflow_mermaid(orchestrator) if use_mermaid else _workflow_ascii(orchestrator)
        except Exception as exc:
            print(f"Failed to render graph: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(content)
        return 0

    # If output is requested, always write ONE combined file containing all 20 cases.
    if args.output:
        try:
            main_mermaid = _workflow_mermaid(orchestrator)
        except Exception as exc:
            print(f"Failed to render main workflow graph: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        sections = _collect_case_sections(orchestrator, list_cases())
        out = Path(args.output)
        if out.suffix.lower() == ".md":
            content = _render_combined_markdown(main_mermaid, sections)
        else:
            # Raw mermaid mode: main graph only (single file). Kept for .mmd compatibility.
            content = main_mermaid.rstrip() + "\n"
        out.write_text(content, encoding="utf-8")
        print(f"Saved graph documentation to {out}")
        return 0

    # Terminal-only case view (no files created).
    if args.case:
        try:
            case = get_case(args.case)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            main_mermaid = _workflow_mermaid(orchestrator)
            main_ascii = _workflow_ascii(orchestrator)
        except Exception as exc:
            print(f"Failed to render main workflow graph: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        sections = _collect_case_sections(orchestrator, [case])
        s = sections[0]
        use_mermaid = args.format == "mermaid"
        if use_mermaid:
            print("# Main LangGraph Workflow")
            print(main_mermaid)
            print(f"\n# Case DAG: {case.case_id} ({case.pattern}, expected: {case.expected_status})")
            if s["error"]:
                print(f"ERROR: {s['error']}")
            else:
                print(_render_case_dag_mermaid(case, s["plan"], s["dag"], s["run"]))
        else:
            print("=== Main LangGraph Workflow ===")
            print(main_ascii)
            print(f"\n=== Case DAG: {case.case_id} ({case.pattern}, expected: {case.expected_status}) ===")
            if s["error"]:
                print(f"ERROR: {s['error']}")
            else:
                print(_render_case_dag_text(case, s["plan"], s["dag"], s["run"]))
        return 0

    # --all to terminal (no output file): print main graph then all case DAGs.
    try:
        main_mermaid = _workflow_mermaid(orchestrator)
        main_ascii = _workflow_ascii(orchestrator)
    except Exception as exc:
        print(f"Failed to render main workflow graph: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    sections = _collect_case_sections(orchestrator, list_cases())
    if args.format == "mermaid":
        print("# Main LangGraph Workflow")
        print(main_mermaid)
        for s in sections:
            case = s["case"]
            print(f"\n# Case {case.case_id} - {case.pattern} (expected: {case.expected_status})")
            if s["error"]:
                print(f"ERROR: {s['error']}")
                continue
            print(_render_case_dag_mermaid(case, s["plan"], s["dag"], s["run"]))
    else:
        print("=== Main LangGraph Workflow ===")
        print(main_ascii)
        for s in sections:
            case = s["case"]
            print(f"\n=== Case DAG: {case.case_id} ({case.pattern}, expected: {case.expected_status}) ===")
            if s["error"]:
                print(f"ERROR: {s['error']}")
                continue
            print(_render_case_dag_text(case, s["plan"], s["dag"], s["run"]))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "graph":
        return _main_graph(argv[1:])

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list:
        for case in list_cases():
            print(f"{case.case_id}\t{case.pattern}\t{case.expected_status}\t{case.goal}")
        return 0

    orchestrator = WorkflowOrchestrator()
    if args.case:
        try:
            case = get_case(args.case)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        results = [orchestrator.run_case(case)]
    else:
        results = [orchestrator.run_case(case) for case in list_cases()]

    if args.json:
        return _print_json(results)
    return _print_table(results)


if __name__ == "__main__":
    raise SystemExit(main())
