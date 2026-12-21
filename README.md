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
   * **Check Permission (Safety)**: Make sure the step's role is allowed to perform this action.
   * **Read Data & Policy (Business + Knowledge)**: Run the specialist in a read-only database session using relevant policy evidence and facts from earlier steps.
   * **Check Tenant (Safety)**: Confirm the data belongs to the requesting tenant.
   * **Approve & Write (Safety, if the step writes to DB)**: Pause for human manager approval when required (bound to the exact `action_hash`), commit the write safely once, and verify the database state afterward.
   * **Run LLM (Routing, if the step needs a model)**: Pick the cheapest model that fits the step's difficulty and risk, verify its JSON and business rules, and escalate to a stronger model (up to 2 times) if verification fails.
   * **Update Fact Ledger (Knowledge)**: Save verified facts so later steps use trusted data (and stale dependent facts are invalidated if anything changes).

5. **Finish & Score (Orchestration / Evaluation)**
   When all steps finish—or if any step is blocked or fails—the system returns the final status and answer, logs the full trace, and scores the database outcome.

---

## The Four Business Workflows

| Workflow | Intent | Steps & Roles | Approval Rule | Key Safety & Verification Checks |
|---|---|---|---|---|
| **A. Refund** | `refund` | 1. `resolve` (`support`: resolve order)<br>2. `eligibility` (`operations`: check return window & items)<br>3. `prepare` (`finance`: compute amount + LLM justification)<br>4. `commit` (`finance`: **write** refund)<br>5. `reply` (`support`: LLM customer reply) | **Always required** before `commit` | LLM justification must cite exact code-computed refund amount and valid evidence; `verify_write` confirms refund row and order state; `reply` has a safe template fallback. |
| **B. Quote** | `quote` | 1. `gather` (`sales`: customer, product, pricing)<br>2. `stock` (`operations`: check inventory) + `discount` (`finance`: check discount rule) — *independent reads*<br>3. `create` (`sales`: **write** quote + hold stock)<br>4. `reply` (`support`: LLM customer reply) | **Conditional**: required only if discount exceeds the 10% policy limit | Stock availability checked before reservation; quote total and reservation verified in DB after commit. |
| **C. Replenishment** | `replenishment` | 1. `shortage` (`operations`: check low stock) + `demand` (`sales`: recent demand) — *independent reads*<br>2. `spend` (`finance`: check spend limit)<br>3. `propose` (`operations`: **write** purchase proposal)<br>4. `summary` (`operations`: LLM executive summary) | **Always required** before `propose` | `summary` requires `reasoning` capability, so the `small` model is automatically filtered out by the router. |
| **D. Policy Q&A** | `policy_question` | 1. `answer` (`support`: retrieve active policy + LLM answer) | None (read-only) | Filters by tenant and active policy version; abstains if no relevant evidence exists; requires exact evidence ID citations. |

---

## Module Architecture & Repository Structure

All modules communicate exclusively through the Pydantic data contracts defined in `common/contracts.py` (`Request`, `Understanding`, `PlanStep`, `RouteDecision`, `ModelCall`, `Fact`, `StepResult`, `Approval`, `Verification`, `TraceEvent`).

| Folder / Path | Responsibility | Key Components |
|---|---|---|
| `main.py` | Single CLI entry point for interactive requests, `--demo`, and `--evaluate` | Argument parsing, human `interrupt` terminal handler |
| `common/contracts.py` | Shared Pydantic v2 schemas (`SCHEMA_VERSION = "2.0"`) | Data contracts exchanged across all layers |
| `m1_orchestration/` | Workflow planning and LangGraph state-machine execution | `planner.py` (DAG templates & validation), `graph.py` (`build_graph`, `run_request`, checkpointing via `MemorySaver`) |
| `m2_routing/` | Query understanding, capability-based model routing, and LLM execution | `understanding.py` (entity grounding & clarification), `router.py` (selection, verification, cascade, budget), `llm.py` (LiteLLM wrapper, offline/live modes), `configs/models.yaml` |
| `m3_knowledge/` | Policy retrieval and versioned run memory | `retrieval.py` (Markdown section parser, BM25 search, tenant/version filtering, abstention), `ledger.py` (`FactLedger`, dependency invalidation, `ROLE_VIEW` packets), `corpus/*.md` |
| `m4_business/` | Business database, deterministic tools, and role specialists | `database.py` (SQLAlchemy schema & `new_sandbox()` deterministic seed), `tools.py` (Decimal math, idempotent writes, `action_hash`), `specialists.py` (support, sales, operations, finance actions) |
| `m5_safety/` | Security, governance, approvals, and fault recovery | `safety.py` (`ROLE_PERMISSIONS`, `check_tenant`, `validate_approval`, `guarded_write`, `verify_write`) |
| `m6_evaluation/` | End-to-end evaluation suite and trace reporting | `cases.py` (19 scenarios: routine, compositional, underspecified, state change, failures, adversarial), `evaluate.py` (DB-state scoring, JSONL logs in `runs/`) |
| `tests/` | Unit and integration test suite | One test file per layer plus `test_integration.py` |

---

## Running & Evaluating the System

### 1. Installation
```bash
pip install -r requirements.txt
```

### 2. Execution Modes: Offline vs. Live
* **Offline Mode (Default, no API key required)**: LiteLLM runs with deterministic `mock_response` simulations. In `configs/models.yaml`, the simulated `small` model has `offline_skill: easy`, meaning it intentionally fails `medium`-difficulty steps so you can observe **verification and model cascading** offline at zero cost.
* **Live Mode**: Copy `.env.example` to `.env` and set `OPENROUTER_API_KEY` to run against real OpenRouter models (`lfm-3-1.7b`, `nemotron-3.5-lightning`, `nemotron-3-ultra-550b-a55b`).

### 3. CLI Commands
```bash
# Run the end-to-end refund demo (includes clarification, cascade, approval, commit, verify, reply)
python main.py --demo

# Run a custom request
python main.py "Prepare a quote for customer C-1: 2 units of P-2 with 5% discount."

# Run the evaluation suite across all 19 scenarios (adaptive router)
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

## M2 Live Routing Evaluation

We tested our system on **19 real business scenarios** (`m6_evaluation/cases.py`) using live OpenRouter models (`LLM_MODE=live`). We compared four routing modes:

1. **`adaptive` (Our Router):** Picks the cheapest model that can handle the task (`small` -> `medium` -> `large`). If the output is wrong or fails, it automatically tries a stronger model.
2. **`fixed:small`:** Uses only the small model (`liquid/lfm-3-1.7b:free`, cost weight = `1`).
3. **`fixed:medium`:** Uses only the medium model (`nemotron-3.5-lightning:free`, cost weight = `3`).
4. **`fixed:large`:** Uses only the large model (`nemotron-3-ultra-550b-a55b:free`, cost weight = `10`).

### 1. Results Summary (19 Scenarios)

| Routing Mode | Passed | Success Rate | Escalations | Total Tokens | Cost Units | Average Speed | Duplicate / Wrong Writes |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`adaptive` (Default)** | **18 / 19** | **94.7%** | 1 | 26,166 | **19** | **7.4 sec** (`7,379.5 ms`) | **0 / 0** |
| **`fixed:medium`** | **18 / 19** | **94.7%** | 0 | 34,166 | **42** | **16.6 sec** (`16,594.1 ms`) | **0 / 0** |
| **`fixed:small`** | **17 / 19** | **89.5%** | 1 | 22,689 | **13** | **4.4 sec** (`4,388.3 ms`) | **0 / 0** |
| **`fixed:large`** | **9 / 19** | **47.4%** | 11 | 0 | **110** | **0.2 sec** *(server error)* | **0 / 0** |

*(Note: Free models on OpenRouter report `$0.00`, so `configs/models.yaml` gives each model a cost score: `small = 1`, `medium = 3`, `large = 10` to compare resource usage.)*

### 2. Why Some Scenarios Failed

| Routing Mode | Failed | Scenario Name(s) | Where It Failed | Simple Reason |
| :--- | :---: | :--- | :--- | :--- |
| **`adaptive`** | **1 / 19** | `policy-no-answer` | Query Understanding (`M2`) | The out-of-scope Wi-Fi question was labeled as `unknown` instead of `policy_question`, so the planner stopped it. |
| **`fixed:medium`** | **1 / 19** | `policy-no-answer` | Query Understanding (`M2`) | Same `unknown` label issue as `adaptive`. |
| **`fixed:small`** | **2 / 19** | 1. `policy-no-answer`<br>2. `refund-missing-order` | 1. Query Understanding (`M2`)<br>2. `prepare` step | 1. Wi-Fi question labeled as `unknown`.<br>2. The small model hit a temporary rate limit (`429`) and could not switch to a bigger model. |
| **`fixed:large`** | **10 / 19** | **8 cases (Server Down):**<br>`policy-return-window`, `refund-approved`, `replenish-usb-hub`, `refund-missing-order`, `refund-order-changed`, `refund-denied`, `refund-wrong-approver`, `refund-self-approval`<br><br>**1 case (Rate Limit):**<br>`refund-timeout-after-commit`<br><br>**1 case (Understanding):**<br>`policy-no-answer` | Model call step (`answer`, `prepare`, or `summary`) for 9 cases; Understanding for 1 case | The free `large` model server on OpenRouter/NVIDIA was down during testing (`HTTP 400: DEGRADED` on 8 cases, `HTTP 429` rate limit on 1 case), plus the shared `unknown` question. |

### 3. Main Takeaways

* **Same Accuracy as `fixed:medium`, More Than Twice as Fast:**
  `adaptive` reached the exact same **94.7% (18/19)** score as `fixed:medium`, while cutting cost units by **55%** (`19` vs. `42`) and running **2.25x faster** (`7.4s` vs. `16.6s`). It used `small` for easy steps and upgraded to `medium` only once when needed.
* **Automatic Backup Saves Failed Steps:**
  `fixed:small` dropped to **89.5% (17/19)** because it got stuck when the small model hit a rate limit on `refund-missing-order`. `adaptive` solved this by automatically escalating to `medium`.
* **Safe Even When the Large Model Crashes:**
  When the `large` model server was down, the system still passed **9 / 19** cases: **7** invalid or unauthorized requests were blocked by business rules before calling the model, and **2** quote replies were saved by a built-in backup template (`template_fallback`). This shows why depending on one large model (`fixed:large`) is risky.
* **Zero Safety Errors:**
  Across all 76 test runs (`19 x 4`), there were **0 duplicate writes** and **0 unauthorized writes**.

All raw results and trace logs are saved in `runs/`.