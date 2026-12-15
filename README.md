# Multi-Agent Business System    

One connected system: a staff request goes in, six modules work on it in one
execution flow, and the business result comes out verified and recorded.

```
request ─► M2 understand ─► (clarify?) ─► M1 plan ─► M1 execute each step ─► finish ─► M6 score
                                                    │
                              M5 permission ─► M4 specialist (DB tools + M3 evidence)
                              ─► M5 tenant check ─► write? M5 approval ─► M5 guarded write ─► M5 verify
                              ─► LLM? M2 route ─► run ─► verify ─► cascade
                              ─► M3 ledger records the facts
```

## Run it

```bash
pip install -r requirements.txt
python main.py --demo                                  # end-to-end refund demo
python main.py "Prepare a quote for customer C-1: 2 units of P-2 with 5% discount."
python main.py --evaluate                              # M6: all 19 scenarios
python main.py --evaluate --router fixed:large         # baseline: always the big model
python -m pytest                                       # 50 tests
```

No API key: **offline mode**. LiteLLM is still called, but with `mock_response`
(no network, no cost). A "small" simulated model fails medium-difficulty steps,
so verification and cascade can be seen offline.
With `OPENROUTER_API_KEY` in `.env` (copy `.env.example`): **live mode**, real models.

The demo request has no order ID, so the system asks for it (clarification),
plans the refund, routes the finance step to the small model, sees it fail
verification, escalates to the medium model, stops for approval, commits the
refund once, verifies the database, and writes the customer reply.

## Folders: who owns what

| Folder / file | Owner | What it does | Connected to |
|---|---|---|---|
| `common/contracts.py` | all (M1 reviews) | Pydantic models every module exchanges: `Request`, `Understanding`, `PlanStep`, `RouteDecision`, `ModelCall`, `Fact`, `StepResult`, `Approval`, `Verification`, `TraceEvent` | everything |
| `main.py` | all | The single entry point (demo, one request, evaluation) | M1 `run_request`, M6 |
| `m1_orchestration/planner.py` | M1 | Fixed plan templates for the 4 request types, DAG validation (no cycles, no write before its checks), pattern label | uses `Understanding` from M2 |
| `m1_orchestration/graph.py` | M1 | The LangGraph workflow: understand → clarify → plan → execute ⇄ approve → finish. Calls M2, M3, M4, M5 in that order for every step. Human input via `interrupt`, state checkpointed | all modules |
| `m2_routing/llm.py` | M2 | `call_model()`: the only LLM call (LiteLLM), measures tokens, latency, cost; live/offline mode | used by understanding + router |
| `m2_routing/understanding.py` | M2 | Step 2: LLM turns text into a validated `Understanding`; values not written in the text are dropped; missing fields → clarification question | called by M1 first |
| `m2_routing/router.py` | M2 | Steps 4-6: pick the cheapest model with the needed capabilities/difficulty/risk, skip models that measured badly, run, verify, cascade | called by M1 for each LLM step |
| `configs/models.yaml` | M2 | Model profiles (capabilities, difficulty, quality, relative cost, price) | router |
| `m3_knowledge/retrieval.py` | M3 | Parses `corpus/*.md` into sections, BM25 search (optional hybrid), tenant + active-version filtering, abstains when nothing is relevant | M4 specialists cite evidence |
| `m3_knowledge/ledger.py` | M3 | Versioned fact ledger: dependent facts invalidated on change, records outrank generated text, role packets | M1 records facts, M4 gets packets |
| `m4_business/database.py` | M4 | SQLAlchemy tables + deterministic seed (`new_sandbox()`) | tools, M5, M6 |
| `m4_business/tools.py` | M4 | Business tools: eligibility, refund calculation/commit, stock, quote, shortage, spend limit. Decimal money, idempotent writes | specialists, M5 |
| `m4_business/specialists.py` | M4 | Support / sales / operations / finance: one function per plan action. Reads data, cites evidence, asks the LLM via an `LLMTask`, prepares (never executes) writes | called by M1 |
| `m5_safety/safety.py` | M5 | Role permissions, tenant check, risk, approval bound to the exact action hash (approver, tenant, expiry, policy version), `guarded_write` with recovery, `verify_write` postconditions | called by M1 before/after every write |
| `m6_evaluation/cases.py` | M6 | 19 scenarios: routine, compositional, missing info, state changes, faults, attacks | evaluate |
| `m6_evaluation/evaluate.py` | M6 | Runs each case through the real `run_request`, scores DB state independently, metrics, JSONL results + traces in `runs/` | M1 |
| `tests/` | each member | One test file per member + `test_integration.py` (whole flow + all scenarios) | |

## The three workflows (from the plan)

* **A. Refund**: support resolves order → operations checks eligibility → finance prepares the amount (LLM writes the justification, must copy the code amount) → approval → guarded commit → verify → support reply.
* **B. Quote**: sales gathers details → operations stock + finance discount (independent reads) → quote + stock reservation (approval only above the 10% discount limit) → reply.
* **C. Replenishment**: operations shortage + sales demand → finance spend limit → approval → simulated purchase proposal → LLM summary (needs `reasoning`, so the small model is never chosen).
* Plus a **policy question** (single agent that cites the active policy).

## M2 routing in short

1. Understanding uses a **fixed** model (`understanding_model` in the YAML) with one fallback, so routing never depends on itself.
2. Hard rules are **not** in M2: M5 checks permission, tenant and approval in the orchestrator before any write. M2 only receives the step risk (high risk → models with quality ≥ 0.8).
3. Selection = filter by capabilities, `max_difficulty`, risk, budget, measured pass rate (after 3 runs, a model passing < 50% of a step type is skipped) → cheapest.
4. Verify = JSON + required keys + the specialist's business check (e.g. amount equals the code-computed amount, citations come from the retrieved evidence).
5. Cascade = next stronger candidate, at most 2 escalations, never when the answer passed. The customer reply falls back to a code-built template if every model fails (the refund is already committed and verified at that point).

No router training: there is not enough validated live execution data yet. The
pass-rate statistics in `Router.stats` are the data to collect first.

## What was removed and why

* `routing/selector`, `routing/supervision`, `experiments/` (≈20k lines + datasets): learned router training/calibration. Research-stage (F13), not supported by validated data; removed per the scope rules.
* `routing/query_only_routing.py` (keyword/regex routing): replaced by LLM query understanding.
* API key pool + rotation in the model adapter: LiteLLM `num_retries` covers retries.
* `orchestration/supervisor`, async scheduler, state-machine module, CLI graph drawing, `graph.md`: a second orchestrator and layers that duplicated the LangGraph workflow.
* M3 `coverage.py`, `dense.py`, `packets.py`, `adapters.py`, `reason_codes.py`, `fact.py`: merged into `retrieval.py` and `ledger.py`.
* `holdout_queries.yaml`, `DECISIONS.md`, `integration_contract.md`: the contracts now live in code.

Not implemented on purpose (optional/stretch in the plan): Docling + Qdrant
(the corpus is small Markdown, an in-memory index is enough), OpenTelemetry/Phoenix
(JSONL traces cover F11), MCP/A2A (F16), Arabic tasks (F17), prompt optimization (F18),
real concurrency for parallel reads (independent reads are identified but run one by one).

