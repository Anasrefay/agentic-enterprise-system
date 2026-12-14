from __future__ import annotations
import json
from pathlib import Path
from datetime import datetime, timezone

def build_trace(task_state, scenario_id: str) -> list[dict]:
    run_id = task_state.request.request_id
    rows = []
    for item in task_state.history:
        rows.append({"run_id": run_id, "scenario_id": scenario_id, "event": "transition", "scope": item.scope, "node_id": item.target_id, "from_status": item.from_status, "to_status": item.to_status, "reason": item.reason, "at": item.at.isoformat()})
    for node_id, result in task_state.results.items():
        out = result.output or {}
        rows.append({"run_id": run_id, "scenario_id": scenario_id, "event": "node_result", "node_id": node_id, "status": result.status.value, "reason": result.reason, "model": out.get("model") or out.get("selected_model"), "total_tokens": out.get("total_tokens"), "latency_ms": out.get("latency_ms"), "cost_usd": out.get("cost_usd"), "at": result.finished_at.isoformat()})
    return rows

def export_trace(task_state, scenario_id: str, directory: str | Path | None = None) -> dict:
    target = Path(directory or "artifacts/traces")
    target.mkdir(parents=True, exist_ok=True)
    rows = build_trace(task_state, scenario_id)
    path = target / f"{task_state.request.request_id}.jsonl"
    path.write_text("".join(json.dumps(row, default=str, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    return {"run_id": task_state.request.request_id, "trace_path": str(path), "trace_events": len(rows)}
