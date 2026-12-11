# Workflow Orchestrator (Offline CLI)

This module adds a deterministic, offline CLI workflow orchestrator built on:

- **LangGraph** for the workflow graph (`route -> plan -> execute -> finalize`)
- **Typed contracts** (`Request`, `Plan`/`PlanNode`, `TaskState`, `StepResult`) from `orchestration/contracts`
- **DAG + async scheduler** (`orchestration/scheduler`) to execute only ready nodes (dependencies completed)
- **Deterministic rule-based routing** and a **structured planner** that emits typed plans

No external APIs or API keys are used. All case data comes from local repo fixtures (domain SQLite seed + knowledge corpus).

## Execution patterns

The planner supports three patterns:

1. **single_agent** – one typed node (e.g., local policy summary or order lookup)
2. **sequential_specialist** – dependent specialist nodes (collect -> assess -> compose)
3. **parallel_read** – independent read nodes run in parallel, then a deterministic merge node

Parallel merge is deterministic: merge reads dependency outputs in declared dependency order.

## 20 development cases

The case catalog (`orchestration/workflow/cases.py`) contains 20 offline cases across all three patterns.
Each case ends in a terminal status with an explicit reason:

- `completed` – all required nodes completed
- `blocked` – cannot proceed (missing input/resource/approval denial/upstream block)
- `failed` – execution/planning/routing failure (unknown task, missing record, timeout, etc.)

## Run

From the repo root (use the project venv):

```powershell
# List cases
.\.venv\Scripts\python -m orchestration.cli.main --list

# Run one case
.\.venv\Scripts\python -m orchestration.cli.main --case SA-01

# Run all 20 cases (default)
.\.venv\Scripts\python -m orchestration.cli.main --all

# JSON output
.\.venv\Scripts\python -m orchestration.cli.main --all --json
```

## Tests

```powershell
.\.venv\Scripts\python -m pytest orchestration/tests -q
```

## Notes / dependency

- Added dependency: `langgraph` (declared in `requirements.txt`) for the workflow graph.
- Existing orchestration scheduler/state/contracts were reused; no unrelated domain/knowledge/routing logic was modified.
