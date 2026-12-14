# Workflow Graph Documentation

This document describes the deterministic, offline workflow orchestrator implemented in `orchestration/workflow/`. It covers the top-level LangGraph, the three plan/DAG patterns produced by the planner, the node-level dependencies and data flow, and the development cases used to exercise the workflow.

> **Implementation scope:** The supplied workflow package contains `graph.py`, `planner.py`, `runner.py`, and `cases.py`. The top-level graph and plan definitions below are taken from those files. Actual scheduling, dependency-release, timeout enforcement, and task-status aggregation are delegated to `orchestration.scheduler.executor.Executor` and `orchestration.state.state_machine`; those implementations are outside this workflow package. Where their internal behavior cannot be verified from the supplied files, this document describes only the contract visible at the workflow boundary.

## 1. Architecture Overview

The system has two graph-like layers with different responsibilities:

1. **Main LangGraph:** A fixed four-node orchestration graph that routes a request, builds a plan, executes it, and finalizes the result.
2. **Internal Plan DAG:** A plan generated for the selected pattern. It contains task nodes (`PlanNode`) and dependency declarations (`depends_on`). The executor runs these planned nodes and records their `StepResult` values in `TaskState`.

The Main LangGraph does not contain every specialist/task node. Instead, its `execute` node delegates the generated plan to the DAG `Executor`.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route -->|no routing error| plan[plan]
    route -->|routing error| finalize[finalize]
    plan -->|no planning error| execute[execute]
    plan -->|planning error| finalize
    execute --> finalize
    finalize --> END([END])
```

### Main graph node responsibilities

| Node | Responsibility | Successful output / effect |
|---|---|---|
| `route` | Selects a workflow pattern using deterministic routing rules. | Writes `pattern` into the graph state. |
| `plan` | Calls `StructuredPlanner.build(...)` to create a typed `Plan`. | Writes `plan` into the graph state. |
| `execute` | Creates a `Request` and `TaskState`, loads the plan, then invokes the DAG executor. | Writes the final `task_state`, or an execution-level status/reason if setup or execution raises an exception. |
| `finalize` | Converts the task state (or an earlier routing/planning error) into a stable result dictionary. | Writes `status`, `reason`, and `result`. |

### Main graph routing conditions

The conditional edges are implemented in `WorkflowOrchestrator._build_graph()`:

- After `route`, the graph checks whether `state["error"]` exists:
  - If yes, go to `finalize`.
  - If no, go to `plan`.
- After `plan`, the graph checks whether `state["error"]` exists:
  - If yes, go to `finalize`.
  - If no, go to `execute`.
- `execute` always proceeds to `finalize`.
- `finalize` proceeds to `END`.

The labels in the Mermaid diagram describe these conditions; they are not additional routing functions.

## 2. Deterministic Routing

`route_pattern(goal, context)` selects the pattern in this priority order:

1. A non-empty explicit `context["pattern"]` takes priority.
2. Recognized task/workflow hints are checked:
   - `task` equal to `policy_summary` or `order_lookup` → `single_agent`.
   - `workflow` equal to `refund_assessment` → `sequential_specialist`.
   - `workflow` equal to `order_policy_snapshot` → `parallel_read`.
3. Goal keywords are checked:
   - `parallel`, `snapshot`, or a combination of `policy`, `order`, and `merge` → `parallel_read`.
   - `assess`, `eligibility`, `decision`, or `sequential` → `sequential_specialist`.
   - `lookup`, `summarize`, or `summary` → `single_agent`.
4. If no rule matches, routing raises `ValueError` and the Main Graph goes directly to `finalize` with status `failed`.

The development cases provide an explicit `context["pattern"]`, so they use the first routing rule.

## 3. Planning and Plan Validation

`StructuredPlanner` is rule-based and offline. It does not ask an LLM to invent a plan. It validates the goal, pattern, and pattern-specific context, then creates a `Plan` containing typed `PlanNode` objects.

Supported patterns and workflow/task identifiers:

| Pattern | Supported task/workflow value | Required context values |
|---|---|---|
| `single_agent` | `task`: `policy_summary` | `topic` |
| `single_agent` | `task`: `order_lookup` | `order_id` |
| `sequential_specialist` | `workflow`: `refund_assessment` | `order_id` |
| `parallel_read` | `workflow`: `order_policy_snapshot` | `order_id`, `topic` |

All plans also require a non-empty `goal` and `pattern`.

Planning error handling in `plan`:

- An error whose message contains `missing required input:` is reported as `blocked`.
- Other planning errors (including unsupported task/workflow/pattern values) are reported as `failed`.
- In either case, the Main Graph skips `execute` and goes to `finalize`.

Therefore, cases that fail during planning do not have a runtime DAG to draw. Their relevant graph is the Main LangGraph path `START → route → plan → finalize → END`.

## 4. Internal Plan DAG Patterns

The arrows in the following diagrams represent the declared `PlanNode.depends_on` relationships. They show dependency order, not direct Python function calls between nodes. The executor is responsible for scheduling eligible nodes.

### 4.1 Single Agent

The planner creates exactly one node with the ID `single_agent` and no dependencies.

```mermaid
flowchart TD
    START([Plan start]) --> single_agent["single_agent"]
    single_agent --> END([Plan complete])
```

Supported tasks:

- `policy_summary`: reads a supported local policy document and produces a deterministic summary.
- `order_lookup`: looks up an order in the local domain database.

The node is dispatched by `case_node_runner` to `_handle_single_agent()` based on `node.params["pattern"]` and `node.params["task"]`.

### 4.2 Sequential Specialist — Refund Assessment

The planner creates three nodes:

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>Support"]
    collect_order --> assess_policy["assess_policy<br/>Policy"]
    assess_policy --> compose_decision["compose_decision<br/>Support"]
    compose_decision --> END([Plan complete])
```

| Node ID | Role | `depends_on` | Declared `input_refs` | Purpose |
|---|---|---|---|---|
| `collect_order` | Support | `[]` | `order_id` | Retrieves the order facts from the local domain database. |
| `assess_policy` | Policy | `[collect_order]` | `collect_order` | Checks refund-policy eligibility using the collected order context and local business rules. |
| `compose_decision` | Support | `[assess_policy]` | `collect_order`, `assess_policy` | Composes the final refund recommendation using both the collected order and policy assessment. |

**Important dependency/data distinction:** `compose_decision` declares only `assess_policy` in `depends_on`, while its `input_refs` name both `collect_order` and `assess_policy`. The runner also reads both results from `state.results`. The dependency edge is therefore `assess_policy → compose_decision`; `collect_order` is an upstream result that remains available in task state, rather than a second direct dependency edge declared by this plan node.

`compose_decision` can be configured to require approval using `context["require_approval"] = true`. In that case, the node is marked `requires_approval=True` in the plan.

### 4.3 Parallel Read — Order and Policy Snapshot

The planner creates two independent read nodes and one merge node:

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>DomainReader"]
    START --> read_policy["read_policy<br/>KnowledgeReader"]
    read_order --> merge_snapshot["merge_snapshot<br/>Merger"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
```

| Node ID | Role | `depends_on` | Declared `input_refs` | Purpose |
|---|---|---|---|---|
| `read_order` | DomainReader | `[]` | `order_id` | Reads the order from the local domain database. |
| `read_policy` | KnowledgeReader | `[]` | `topic` | Reads evidence from a supported local policy document. |
| `merge_snapshot` | Merger | `[read_order, read_policy]` | `read_order`, `read_policy` | Combines the two outputs into a deterministic snapshot. |

`read_order` and `read_policy` have no dependencies on each other, so both are eligible before `merge_snapshot`. The plan expresses that they are independent; actual concurrent scheduling is performed by the external `Executor` and should be verified in its implementation. `merge_snapshot` declares both reads as dependencies and checks that both results are present before merging them.

## 5. Node Execution, State, and Data Flow

The execution path in `_execute_node()` is:

1. Copy the request context and goal from the Main Graph state.
2. Create a `Request(goal=..., context=...)`.
3. Create a new `TaskState` from that request.
4. Call `load_plan(task_state, plan.nodes)` to load the planned nodes into the task state.
5. Define the approval callback used by the executor.
6. If `context["node_timeout_s"]` is supplied, attempt to copy it into the request constraints as the node timeout.
7. Run `Executor(runner=case_node_runner, approval_gate=approval_gate).run(task_state)`.
8. Return the resulting task state to the Main Graph.

### How node results are shared

The runner returns a `StepResult` for each planned node. The handlers access prior outputs through `TaskState.results`:

- `assess_policy` reads `state.results["collect_order"]`.
- `compose_decision` reads `state.results["collect_order"]` and `state.results["assess_policy"]`.
- `merge_snapshot` reads the results for every node listed in its `depends_on`.

The workflow package therefore uses the task state as the shared result store. A node does not directly call the next node; the executor controls when nodes are run and passes the current task state to the runner.

### Runner dispatch

`case_node_runner` dispatches by `node.params["pattern"]`:

| Pattern | Handler |
|---|---|
| `single_agent` | `_handle_single_agent()` |
| `sequential_specialist` | `_handle_sequential()` |
| `parallel_read` | `_handle_parallel()` |

The handlers use local domain data and files under the knowledge corpus. The runner documentation explicitly states that these development cases do not call external APIs.

### Approval behavior

The approval callback in `graph.py` follows this rule:

- If `context` contains the key `approved`, its boolean value is returned.
- If the key is absent, approval is denied (`False`).

This callback matters for nodes marked `requires_approval=True`. In the supplied cases, the approval-gated node is `compose_decision` in SS-06 and SS-07.

### Timeout behavior

The runner supports a test-only timeout simulation: when a node has `params["simulate_timeout"] is True`, it sleeps for `0.2` seconds before dispatching to its handler. The planner sets this flag for the selected node using `context["simulate_timeout_node"]`.

The graph passes `context["node_timeout_s"]` into the request constraints when possible. The actual timeout enforcement and resulting scheduler behavior belong to the external `Executor`, which is not included in the supplied workflow package. PR-07 documents the observed timeout outcome for the configured case.

## 6. Statuses and Error Categories

The workflow reports one of three terminal statuses:

| Status | Meaning in this workflow |
|---|---|
| `completed` | The task finished successfully. |
| `blocked` | The task could not proceed because a required input/resource/approval/dependency was unavailable or denied. |
| `failed` | An unsupported operation, missing record, invalid plan, timeout, or other execution error caused failure. |

Examples from the supplied cases:

- Missing required planning input → `blocked` before the DAG is executed.
- Unsupported task/workflow → `failed` during planning.
- Missing local policy document → the relevant runtime node returns `blocked`.
- Order record not found → the relevant runtime node returns `failed`.
- Approval denied → the approval-gated node is blocked.
- A failed or blocked upstream node can prevent a dependent node from completing.

`finalize` normalizes the task status to `completed`, `blocked`, or `failed`. If there is no `task_state` (for example, routing or planning failed), it uses the status and reason already written into the Main Graph state. The final result contains `case_id`, `pattern`, `status`, `reason`, `goal`, `node_statuses`, `node_reasons`, and `outputs`.

> **Status aggregation note:** The exact precedence used when multiple node statuses exist (for example, a failed node plus a blocked dependent node) is determined by the external task state machine/executor. That implementation is not part of the supplied workflow folder, so this document does not infer its internal precedence rules.

## 7. Development Case Summary

The following table preserves the expected and observed outcomes in the workflow case documentation.

| Case | Pattern | Expected | Observed | Main reason / behavior |
|---|---|---|---|---|
| SA-01 | `single_agent` | `completed` | `completed` | Policy summary completed successfully. |
| SA-02 | `single_agent` | `completed` | `completed` | Order lookup completed successfully. |
| SA-03 | `single_agent` | `blocked` | `blocked` | Missing required input: `order_id`; planning stops before a plan is executed. |
| SA-04 | `single_agent` | `failed` | `failed` | Unsupported single-agent task: `unknown_task`; planning stops before a plan is executed. |
| SA-05 | `single_agent` | `blocked` | `blocked` | Runtime node is blocked because the requested policy document does not exist. |
| SA-06 | `single_agent` | `failed` | `failed` | Runtime node fails because order `ORD-9999` is not found. |
| SS-01 | `sequential_specialist` | `blocked` | `blocked` | Refund write is blocked because this case supplies no approval. |
| SS-02 | `sequential_specialist` | `blocked` | `blocked` | Refund write is blocked because this case supplies no approval. |
| SS-03 | `sequential_specialist` | `blocked` | `blocked` | Missing required input: `order_id`; planning stops before a plan is executed. |
| SS-04 | `sequential_specialist` | `failed` | `failed` | `collect_order` fails because order `ORD-4040` is not found; downstream work cannot complete. |
| SS-05 | `sequential_specialist` | `failed` | `failed` | Unsupported workflow: `unknown_workflow`; planning stops before a plan is executed. |
| SS-06 | `sequential_specialist` | `blocked` | `blocked` | `compose_decision` is approval-gated and approval is denied. |
| SS-07 | `sequential_specialist` | `completed` | `completed` | `compose_decision` is approval-gated and approval is granted. |
| PR-01 | `parallel_read` | `completed` | `completed` | Both read nodes complete and `merge_snapshot` combines their outputs. |
| PR-02 | `parallel_read` | `completed` | `completed` | Parallel read and merge complete for the shipping policy topic. |
| PR-03 | `parallel_read` | `blocked` | `blocked` | Missing required input: `order_id`; planning stops before a plan is executed. |
| PR-04 | `parallel_read` | `blocked` | `blocked` | `read_policy` is blocked because the policy document is unavailable; `merge_snapshot` cannot complete. |
| PR-05 | `parallel_read` | `failed` | `failed` | `read_order` fails because order `ORD-9999` is not found; merge cannot complete. |
| PR-06 | `parallel_read` | `failed` | `failed` | Unsupported workflow: `unknown_snapshot`; planning stops before a plan is executed. |
| PR-07 | `parallel_read` | `failed` | `failed` | `read_policy` is configured to simulate a delay and the case observes a timeout; merge cannot complete. |

## 8. Individual Case Graphs

The following diagrams show the plan shape and the observed node status for each case. Cases that fail during planning have no internal plan DAG; for those cases, the Main LangGraph path is shown instead.

### 8.1 Single-agent cases

#### SA-01 — Policy summary (`completed`)

```mermaid
flowchart TD
    START([Plan start]) --> single_agent["single_agent<br/>completed"]
    single_agent --> END([Plan complete])
    style single_agent fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### SA-02 — Order lookup (`completed`)

```mermaid
flowchart TD
    START([Plan start]) --> single_agent["single_agent<br/>completed"]
    single_agent --> END([Plan complete])
    style single_agent fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### SA-03 — Missing `order_id` (`blocked` during planning)

No internal DAG is created because the planner rejects the missing required input.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>missing required input: order_id"]
    plan --> finalize["finalize<br/>blocked"]
    finalize --> END([END])
    style plan fill:#ffe7a3,stroke:#333,stroke-width:1px
    style finalize fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### SA-04 — Unsupported task (`failed` during planning)

No internal DAG is created because `unknown_task` is not supported by the planner.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>unsupported task: unknown_task"]
    plan --> finalize["finalize<br/>failed"]
    finalize --> END([END])
    style plan fill:#f7c5c5,stroke:#333,stroke-width:1px
    style finalize fill:#f7c5c5,stroke:#333,stroke-width:1px
```

#### SA-05 — Policy document unavailable (`blocked` at runtime)

```mermaid
flowchart TD
    START([Plan start]) --> single_agent["single_agent<br/>blocked"]
    single_agent --> END([Plan complete])
    style single_agent fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### SA-06 — Order not found (`failed` at runtime)

```mermaid
flowchart TD
    START([Plan start]) --> single_agent["single_agent<br/>failed"]
    single_agent --> END([Plan complete])
    style single_agent fill:#f7c5c5,stroke:#333,stroke-width:1px
```

### 8.2 Sequential-specialist cases

#### SS-01 — Refund assessment (`blocked` — approval required)

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>completed"]
    collect_order --> assess_policy["assess_policy<br/>completed"]
    assess_policy --> compose_decision["compose_decision<br/>completed"]
    compose_decision --> END([Plan complete])
    style collect_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style assess_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style compose_decision fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### SS-02 — Ineligible order handled (`blocked` — approval required)

The policy assessment can conclude that the order is ineligible, but the workflow's refund write step remains blocked because this case does not supply an approval.

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>completed"]
    collect_order --> assess_policy["assess_policy<br/>completed"]
    assess_policy --> compose_decision["compose_decision<br/>completed"]
    compose_decision --> END([Plan complete])
    style collect_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style assess_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style compose_decision fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### SS-03 — Missing `order_id` (`blocked` during planning)

No internal DAG is created because the planner rejects the missing required input.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>missing required input: order_id"]
    plan --> finalize["finalize<br/>blocked"]
    finalize --> END([END])
    style plan fill:#ffe7a3,stroke:#333,stroke-width:1px
    style finalize fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### SS-04 — Order not found (`failed`)

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>failed"]
    collect_order --> assess_policy["assess_policy<br/>blocked"]
    assess_policy --> compose_decision["compose_decision<br/>blocked"]
    compose_decision --> END([Plan complete])
    style collect_order fill:#f7c5c5,stroke:#333,stroke-width:1px
    style assess_policy fill:#ffe7a3,stroke:#333,stroke-width:1px
    style compose_decision fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### SS-05 — Unsupported workflow (`failed` during planning)

No internal DAG is created because `unknown_workflow` is not supported by the planner.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>unsupported workflow: unknown_workflow"]
    plan --> finalize["finalize<br/>failed"]
    finalize --> END([END])
    style plan fill:#f7c5c5,stroke:#333,stroke-width:1px
    style finalize fill:#f7c5c5,stroke:#333,stroke-width:1px
```

#### SS-06 — Approval denied (`blocked`)

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>completed"]
    collect_order --> assess_policy["assess_policy<br/>completed"]
    assess_policy --> compose_decision["compose_decision<br/>blocked: approval denied"]
    compose_decision --> END([Plan complete])
    style collect_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style assess_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style compose_decision fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### SS-07 — Approval granted (`completed`)

```mermaid
flowchart TD
    START([Plan start]) --> collect_order["collect_order<br/>completed"]
    collect_order --> assess_policy["assess_policy<br/>completed"]
    assess_policy --> compose_decision["compose_decision<br/>completed"]
    compose_decision --> END([Plan complete])
    style collect_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style assess_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style compose_decision fill:#c8f7c5,stroke:#333,stroke-width:1px
```

### 8.3 Parallel-read cases

#### PR-01 — Refund policy and order snapshot (`completed`)

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>completed"]
    START --> read_policy["read_policy<br/>completed"]
    read_order --> merge_snapshot["merge_snapshot<br/>completed"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
    style read_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style read_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style merge_snapshot fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### PR-02 — Shipping policy and order snapshot (`completed`)

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>completed"]
    START --> read_policy["read_policy<br/>completed"]
    read_order --> merge_snapshot["merge_snapshot<br/>completed"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
    style read_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style read_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style merge_snapshot fill:#c8f7c5,stroke:#333,stroke-width:1px
```

#### PR-03 — Missing `order_id` (`blocked` during planning)

No internal DAG is created because the planner rejects the missing required input.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>missing required input: order_id"]
    plan --> finalize["finalize<br/>blocked"]
    finalize --> END([END])
    style plan fill:#ffe7a3,stroke:#333,stroke-width:1px
    style finalize fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### PR-04 — Policy document unavailable (`blocked`)

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>completed"]
    START --> read_policy["read_policy<br/>blocked"]
    read_order --> merge_snapshot["merge_snapshot<br/>blocked"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
    style read_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style read_policy fill:#ffe7a3,stroke:#333,stroke-width:1px
    style merge_snapshot fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### PR-05 — Order not found (`failed`)

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>failed"]
    START --> read_policy["read_policy<br/>completed"]
    read_order --> merge_snapshot["merge_snapshot<br/>blocked"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
    style read_order fill:#f7c5c5,stroke:#333,stroke-width:1px
    style read_policy fill:#c8f7c5,stroke:#333,stroke-width:1px
    style merge_snapshot fill:#ffe7a3,stroke:#333,stroke-width:1px
```

#### PR-06 — Unsupported workflow (`failed` during planning)

No internal DAG is created because `unknown_snapshot` is not supported by the planner.

```mermaid
flowchart TD
    START([START]) --> route[route]
    route --> plan["plan<br/>unsupported workflow: unknown_snapshot"]
    plan --> finalize["finalize<br/>failed"]
    finalize --> END([END])
    style plan fill:#f7c5c5,stroke:#333,stroke-width:1px
    style finalize fill:#f7c5c5,stroke:#333,stroke-width:1px
```

#### PR-07 — Simulated timeout in `read_policy` (`failed`)

```mermaid
flowchart TD
    START([Plan start]) --> read_order["read_order<br/>completed"]
    START --> read_policy["read_policy<br/>failed: timeout"]
    read_order --> merge_snapshot["merge_snapshot<br/>blocked"]
    read_policy --> merge_snapshot
    merge_snapshot --> END([Plan complete])
    style read_order fill:#c8f7c5,stroke:#333,stroke-width:1px
    style read_policy fill:#f7c5c5,stroke:#333,stroke-width:1px
    style merge_snapshot fill:#ffe7a3,stroke:#333,stroke-width:1px
```

## 9. Implementation Notes and Boundaries

- The workflow is **offline and deterministic** for these development cases. `runner.py` reads local domain data and the local knowledge corpus; it does not call external APIs.
- The planner creates fixed, supported plan structures. It is not an autonomous LLM planner.
- The Main LangGraph is fixed; the internal plan shape depends on the selected pattern and validated context.
- `depends_on` expresses scheduling dependencies. `input_refs` documents which named inputs/results a node expects; the two fields should not be treated as interchangeable.
- The `parallel_read` plan makes `read_order` and `read_policy` independent. Confirm actual concurrent execution and timeout mechanics in `orchestration/scheduler/executor.py`.
- Confirm status-transition and task-level aggregation details in `orchestration/state/state_machine.py` and the task-state contract.
