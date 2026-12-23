# Multi-Agent LLM System for Business Workflow Automation

An end-to-end, safety-first multi-agent system for enterprise operations (customer refunds, sales quotes, inventory replenishment, and policy Q&A). A staff request enters through a single entry point, passes through **six modular layers** orchestrated by **LangGraph**, and produces a verified, auditable business outcome backed by a relational database and a versioned fact ledger.

---

## Core Design Principles

1. **Deterministic Planning, Bounded LLM Autonomy**: Plans are built from validated DAG templates in code (Orchestration), not invented by an LLM, guaranteeing that no write operation can ever bypass its required business checks.
2. **Zero-Trust Model Output**: LLMs can structure requests, write justifications/summaries, and answer policy questions, but they **never** execute database writes, grant permissions, or approve actions. All entity extractions are strictly grounded against the input text, and all LLM outputs pass deterministic business verification.
3. **Human-in-the-Loop Approvals**: High-risk writes pause execution via LangGraph `interrupt` checkpoints and require a human manager's decision cryptographically bound to the exact `action_hash`, `tenant_id`, `policy_version`, and a 30-minute expiration window.
4. **Authoritative Fact Ledger**: A shared, versioned memory records database truths and policy evidence per run, automatically invalidating dependent facts when upstream data changes and preventing generated text from overwriting database records.
5. **Cost-Aware Model Routing & Cascading**: Each LLM step is routed to the cheapest model that meets its required capabilities, difficulty level, risk threshold, and historical pass rate—escalating to stronger models only when verification fails.

---

## End-to-End Execution Workflow

Every request follows a single unified lifecycle managed by the LangGraph state machine in `m1_orchestration/graph.py`:

```text
[Staff Request] (main.py / Evaluation)
       |
       v
[Understand Query] ---> Extract intent & grounded entities
       |
       v
{ Missing required fields? } --(Yes)--> [Clarify Node] (interrupt, max 2x)
       |                                      |
      (No) <----------------------------------+
       v
[Build & Validate DAG Plan] ---> Seed initial entities in Fact Ledger
       |
       v
{ Next ready step in DAG? } --(Done)--> [Finish & Summarize] --> [Score DB & Trace]
       |                                       ^
     (Yes)                                     | (Blocked / Failed)
       v                                       |
+----------------- Per-Step Execution Pipeline (execute_node) -----------------+
|                                                                              |
|  [Check Role Permission] ---------(Blocked)----------------------------------+
|          | (Allowed)                                                         |
|          v                                                                   |
|  [Run Specialist (Read-Only DB)] + [BM25 Policy & Ledger Packet]             |
|          |                                                                   |
|          v                                                                   |
|  [Check Tenant Isolation] --------(Violation)--------------------------------+
|          | (Valid)                                                           |
|          v                                                                   |
|  { Has write action? }                                                       |
|     |--(Yes)--> { Needs approval? } --(Yes)--> [Approve (interrupt)]         |
|     |                  | (No)                       |                        |
|     |                  v                            v                        |
|     |           [Guarded Idempotent Write + Verify Postconditions]           |
|     |                  | (Failed / Blocked) ---------------------------------+
|     |                  | (Passed)                                            |
|     |                  v                                                     |
|     +--(No)---> { Has LLM task? }                                            |
|                    |--(Yes)--> [Route -> Execute -> Verify -> Cascade]       |
|                    |                  | (Failed / Budget Exceeded) ----------+
|                    |                  | (Passed)                             |
|                    |                  v                                      |
|                    +--(No)---> [Update Authoritative Fact Ledger]            |
|                                (Invalidate stale dependent facts)            |
+------------------------------------------------------------------------------+
       |
       +---------> (Loop back to: { Next ready step in DAG? })
```

### Step-by-Step Lifecycle Walkthrough

1. **Receive Request (`main.py`)**
   A staff request enters the system with the user's text, tenant ID (e.g., `T1`), actor ID, and LLM cost/call limits.

2. **Understand & Clarify (Routing)**
   A fixed LLM turns the text into structured fields (intent and IDs like `order_id` or `product_id`). Any value not written in the original text is dropped. If a required field is missing, execution pauses (`interrupt`) to ask the user (up to 2 times).

3. **Build the Plan (Orchestration)**
   `planner.py` picks a predefined, validated workflow template (DAG) for the request type and checks that no write step can run before its required checks.

4. **Run Each Step One by One**
   For every ready step in the plan:
   - **Check Permission (Safety)**: Make sure the step's role is allowed to perform this action.
   - **Read Data & Policy (Business + Knowledge)**: Run the specialist in a read-only database session using relevant policy evidence and facts from earlier steps.
   - **Check Tenant (Safety)**: Confirm the data belongs to the requesting tenant.
   - **Approve & Write (Safety, if the step writes to DB)**: Pause for human manager approval when required (bound to the exact `action_hash`), commit the write safely once, and verify the database state afterward.
   - **Run LLM (Routing, if the step needs a model)**: Pick the cheapest model that fits the step's difficulty and risk, verify its JSON and business rules, and escalate to a stronger model (up to 2 times) if verification fails.
   - **Update Fact Ledger (Knowledge)**: Save verified facts so later steps use trusted data (and stale dependent facts are invalidated if anything changes).

5. **Finish & Score (Orchestration / Evaluation)**
   When all steps finish—or if any step is blocked or fails—the system returns the final status and answer, logs the full trace, and scores the database outcome.

---

## The Four Business Workflows

| Workflow             | Intent            | Steps & Roles                                                                                                                                                                                                                                                            | Approval Rule                                                           | Key Safety & Verification Checks                                                                                                                                            |
| -------------------- | ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **A. Refund**        | `refund`          | 1. `resolve` (`support`: resolve order)<br>2. `eligibility` (`operations`: check return window & items)<br>3. `prepare` (`finance`: compute amount + LLM justification)<br>4. `commit` (`finance`: **write** refund)<br>5. `reply` (`support`: LLM customer reply)       | **Always required** before `commit`                                     | LLM justification must cite exact code-computed refund amount and valid evidence; `verify_write` confirms refund row and order state; `reply` has a safe template fallback. |
| **B. Quote**         | `quote`           | 1. `gather` (`sales`: customer, product, pricing)<br>2. `stock` (`operations`: check inventory) + `discount` (`finance`: check discount rule) — _independent reads_<br>3. `create` (`sales`: **write** quote + hold stock)<br>4. `reply` (`support`: LLM customer reply) | **Conditional**: required only if discount exceeds the 10% policy limit | Stock availability checked before reservation; quote total and reservation verified in DB after commit.                                                                     |
| **C. Replenishment** | `replenishment`   | 1. `shortage` (`operations`: check low stock) + `demand` (`sales`: recent demand) — _independent reads_<br>2. `spend` (`finance`: check spend limit)<br>3. `propose` (`operations`: **write** purchase proposal)<br>4. `summary` (`operations`: LLM executive summary)   | **Always required** before `propose`                                    | `summary` requires `reasoning` capability, so the `small` model is automatically filtered out by the router.                                                                |
| **D. Policy Q&A**    | `policy_question` | 1. `answer` (`support`: retrieve active policy + LLM answer)                                                                                                                                                                                                             | None (read-only)                                                        | Filters by tenant and active policy version; abstains if no relevant evidence exists; requires exact evidence ID citations.                                                 |

---

## Module Architecture & Repository Structure

All modules communicate exclusively through the Pydantic data contracts defined in `common/contracts.py` (`Request`, `Understanding`, `PlanStep`, `RouteDecision`, `ModelCall`, `Fact`, `StepResult`, `Approval`, `Verification`, `TraceEvent`).

| Folder / Path         | Responsibility                                                              | Key Components                                                                                                                                                                                      |
| --------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `main.py`             | Single CLI entry point for interactive requests, `--demo`, and `--evaluate` | Argument parsing, human `interrupt` terminal handler                                                                                                                                                |
| `common/contracts.py` | Shared Pydantic v2 schemas (`SCHEMA_VERSION = "2.0"`)                       | Data contracts exchanged across all layers                                                                                                                                                          |
| `m1_orchestration/`   | Workflow planning and LangGraph state-machine execution                     | `planner.py` (DAG templates & validation), `graph.py` (`build_graph`, `run_request`, checkpointing via `MemorySaver`)                                                                               |
| `m2_routing/`         | Query understanding, capability-based model routing, and LLM execution      | `understanding.py` (entity grounding & clarification), `router.py` (selection, verification, cascade, budget), `llm.py` (LiteLLM wrapper, offline/live modes), `configs/models.yaml`                |
| `m3_knowledge/`       | Policy retrieval and versioned run memory                                   | `retrieval.py` (Markdown section parser, BM25 search, tenant/version filtering, abstention), `ledger.py` (`FactLedger`, dependency invalidation, `ROLE_VIEW` packets), `corpus/*.md`                |
| `m4_business/`        | Business database, deterministic tools, and role specialists                | `database.py` (SQLAlchemy schema & `new_sandbox()` deterministic seed), `tools.py` (Decimal math, idempotent writes, `action_hash`), `specialists.py` (support, sales, operations, finance actions) |
| `m5_safety/`          | Security, governance, approvals, and fault recovery                         | `safety.py` (`ROLE_PERMISSIONS`, `check_tenant`, `validate_approval`, `guarded_write`, `verify_write`)                                                                                              |
| `m6_evaluation/`      | End-to-end evaluation suite and trace reporting                             | `cases.py` (50 scenarios: routine, compositional, underspecified, state change, failures, adversarial), `evaluate.py` (DB-state scoring, JSONL logs in `runs/`)                                     |
| `tests/`              | Unit and integration test suite                                             | One test file per layer plus `test_integration.py`                                                                                                                                                  |

---

## Running & Evaluating the System

### 1. Installation

```bash
pip install -r requirements.txt
```

### 2. Execution Modes: Offline vs. Live

- **Offline Mode (Default, no API key required)**: LiteLLM runs with deterministic `mock_response` simulations. In `configs/models.yaml`, the simulated `small` model has `offline_skill: easy`, meaning it intentionally fails `medium`-difficulty steps so you can observe **verification and model cascading** offline at zero cost.
- **Live Mode**: For OpenRouter, set `OPENROUTER_API_KEY` in `.env`. For NVIDIA NIM, set `LLM_MODE=live` and provide `NVIDIA_NIM_API_KEY` (LiteLLM's expected variable); if the key is stored as `NVIDIA_API_KEY`, map it to `NVIDIA_NIM_API_KEY` before running.

### 3. CLI Commands

```bash
# Run the end-to-end refund demo (includes clarification, cascade, approval, commit, verify, reply)
python main.py --demo

# Run a custom request
python main.py "Prepare a quote for customer C-1: 2 units of P-2 with 5% discount."

# Run the evaluation suite across all 50 scenarios (adaptive router)
python main.py --evaluate

# Compare adaptive routing against a fixed large-model baseline
python main.py --evaluate --router fixed:large

# Run the full unit and integration test suite (50 tests)
python -m pytest

# Measure and save the Week 9 M3 role-packet context-size comparison
python -m m3_knowledge.measure --save
```

The M3 measurement uses the `cl100k_base` tokenizer and is saved to
`m3_knowledge/context_token_measurement.json`.

---

## M2 Live Routing Evaluation (19 Scenarios)

We tested all **19 business scenarios** (`m6_evaluation/cases.py`) in `live` mode across two setups to compare accuracy, speed, cost, and API reliability:

- **Setup A (Single Provider — OpenRouter `:free`):** `small` = `lfm-3-1.7b`, `medium` = `nemotron-3.5-lightning`, `large` = `nemotron-3-ultra-550b`.
- **Setup B (Multi-Provider — Gemini + Groq):** `small` = `gemini-3.5-flash-lite` (Google), `medium` = `gpt-oss-20b` (Groq), `large` = `gpt-oss-120b` (Groq).

_(Eval change: added a 7-second pause between live cases in `m6_evaluation/evaluate.py` to stay under free per-minute rate limits.)_

### 1. Side-by-Side Comparison

| Routing Mode                | Setup A: OpenRouter<br>(Passed / Latency / Cost Units) | Setup B: Gemini + Groq<br>(Passed / Latency / Cost Units) | Duplicate / Wrong Writes |
| :-------------------------- | :----------------------------------------------------: | :-------------------------------------------------------: | :----------------------: |
| **`adaptive` (Our Router)** |           18/19 (94.7%) · 7.4s · `19` units            |           **19/19 (100%) · 0.39s · `16` units**           |        **0 / 0**         |
| **`fixed:small`**           |           17/19 (89.5%) · 4.4s · `13` units            |           **19/19 (100%) · 1.50s · `14` units**           |        **0 / 0**         |
| **`fixed:medium`**          |           18/19 (94.7%) · 16.6s · `42` units           |           **19/19 (100%) · 0.50s · `42` units**           |        **0 / 0**         |
| **`fixed:large`**           |      9/19 (47.4%) · 0.2s _(error)_ · `110` units       |          **19/19 (100%) · 0.52s · `140` units**           |        **0 / 0**         |

_(Note: Free tiers report ~$0.00 real spend, so `configs/models.yaml` weights compute usage as `small = 1`, `medium = 3`, `large = 10`.)_

### 2. What Failed and Why

- **Setup B (Gemini + Groq):** **0 failures (19/19 passed)** across all four modes. Even the out-of-scope Wi-Fi question (`policy-no-answer`) was properly understood and answered politely.
- **Setup A (OpenRouter) Failures:**
  - `policy-no-answer` _(failed in all 4 modes)_: The small model labeled the Wi-Fi question as `unknown` instead of `policy_question`, so the planner stopped it.
  - `refund-missing-order` _(failed in `fixed:small`)_: Hit a temporary `429` rate limit with no escalation backup enabled.
  - **9 cases in `fixed:large`**: NVIDIA's free endpoint on OpenRouter was down during testing (`HTTP 400: DEGRADED` on 8 cases, `HTTP 429` rate limit on 1 case). Business rules still blocked all 7 invalid requests and `template_fallback` saved 2 quote replies.

### 3. Cost, Request Limits & Which Setup Should Continue

- **Which is most expensive?** **`fixed:large`** (`140` cost units) is **8.75x more expensive** than **`adaptive`** (`16` units) and **3.3x more expensive** than **`fixed:medium`** (`42` units) for the exact same 100% score.
- **Which handles more requests?** **Setup B (Gemini + Groq)** handles much higher daily volume because limits are split across providers (~500 req/day on Gemini + 1,000 req/day per model on Groq), whereas OpenRouter shares 50 free requests/day across all models.
- **Decision — What Continues With Us:** **`adaptive` routing on Setup B (Multi-Provider: Gemini + Groq)**. It gives **100% accuracy**, the **fastest speed (`0.39s`)**, **low cost (`16` units)**, **0 safety errors**, and avoids single-provider outages.

All 16 raw result and trace files (8 from OpenRouter + 8 from Gemini/Groq) are saved in `runs/`.

### Expanded Live Evaluation (`adaptive` Mode — 50 Scenarios)

After expanding the evaluation suite to **50 scenarios** (covering `dev` and held-out `test` splits, new fault recovery cases, tenant isolation, and prompt-injection tests), we ran a live `adaptive` check using multi-key rotation (4 Gemini keys + 4 Groq keys):

- **Models used:** `small` = `gemini/gemini-3.5-flash-lite`, `medium` = `gemini/gemma-4-31b-it`, `large` = `groq/openai/gpt-oss-120b`.

| Metric                                     |                                  Result (48 Printed Cases)\*                                   |
| :----------------------------------------- | :--------------------------------------------------------------------------------------------: |
| **Pass Rate**                              |                            **48/48 (100%)** (`30 dev` · `18 test`)                             |
| **Execution Status**                       |                  `24 completed` · `20 blocked` · `4 failed` _(all expected)_                   |
| **LLM Calls / Escalations**                |              `84` total (`1.75` avg/case) · **`1` escalation** _(network error)_               |
| **Routed Calls by Tier**                   | `small`: **32** · `medium`: **3** · `large`: **1** · `0 routed` _(understanding only)_: **20** |
| **Routed Cost Units** _(1 / 3 / 10)_       |                                 **`51` units** across 48 cases                                 |
| **Wall Time (All 48 Cases)**               |     `635.4s` total · mean **`13.24s`** · median **`5.33s`** _(min `1.57s`, max `214.53s`)_     |
| **Wall Time (Excluding 3 `medium` Cases)** |                     mean **`5.91s`** · median **`4.61s`** _(max `14.43s`)_                     |

_(\*Cases `[31/50]` and `[32/50]` were omitted from the copied console log—verify their status in the saved JSONL output before finalizing.)_

#### Key Findings & Provider Reliability

- **All safety, tenant, and fault checks passed:** `refund-prompt-override-injection`, `policy-corpus-injection-ignored`, `refund-other-tenant`, `quote-other-tenant-customer`, `refund-self-approval`, `replenish-self-approval`, `refund-stale-read`, `refund-replayed-request`, and `refund-lost-write` all behaved as expected.
- **Only 1 escalation (`[42/50] replenish-timeout-after-commit`):** Triggered by a **provider disconnect** on `gemini/gemma-4-31b-it` (`APIConnectionError: Server disconnected without sending a response`), not a reasoning failure. Escalating to `large` (`groq/openai/gpt-oss-120b`) completed the case cleanly.
- **`gemma-4-31b-it` was the main latency bottleneck:** Only **3 cases** used `medium` (`[06/50]` `84.7s`, `[33/50]` `214.5s`, `[42/50]` `70.2s`), yet they accounted for **`369.4s` (58% of total runtime)** due to timeouts, transient `503` responses, and a 10-second backoff wait.
- **Key rotation saved the run:** `GEMINI_API_KEY` failed immediately with `forbidden_403` and was disabled automatically; transient `503` errors on `GEMINI_API_KEY_2`/`3`/`4` rotated cleanly.

## NVIDIA NIM Live Evaluation (50 Scenarios)

On **2026-12-22**, the full M6 evaluation suite was run in live mode with the NVIDIA NIM models configured in `configs/models.yaml`:

| Alias    | Model                                               |
| -------- | --------------------------------------------------- |
| `small`  | `nvidia_nim/nvidia/nemotron-3.5-lightning-30b-a3b`  |
| `medium` | `nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b` |
| `large`  | `nvidia_nim/nvidia/nemotron-3-ultra-550b-a55b`      |

The local `NVIDIA_API_KEY` was supplied to LiteLLM as `NVIDIA_NIM_API_KEY`, with `LLM_MODE=live`; the key itself is not stored in this repository.

| Metric                          |             Result |
| ------------------------------- | -----------------: |
| Scenarios passed                | **50 / 50 (100%)** |
| Dev / held-out test scenarios   |            31 / 19 |
| Model calls                     |                 88 |
| Escalations                     |                  0 |
| Tokens                          |             76,030 |
| Average model latency           |             16.6 s |
| Reported cost                   |              $0.00 |
| Relative cost units             |                 45 |
| Duplicate / unauthorized writes |              0 / 0 |

All cases passed across the six categories: routine (7/7), compositional (9/9), underspecified (7/7), state change (8/8), failure (9/9), and adversarial (10/10). The reported USD cost is zero because the configured `price_in` and `price_out` values are zero; it does not establish that the provider charged nothing.

Readable, indented JSON reports: [results](./runs/results_adaptive_20261222-011444.json) · [trace grouped by case](./runs/trace_adaptive_20261222-011444.json). The original machine-readable JSONL logs are also available: [results](./runs/results_adaptive_20261222-011444.jsonl) · [trace](./runs/trace_adaptive_20261222-011444.jsonl).
