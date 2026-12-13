# agentic-enterprise-system

A Multi-Agent AI System for Intelligent Business Operations, Decision-Making, and Controlled Execution.

## knowledge/

Policy evidence, retrieval, and the fact ledger.

| File                                    | What it does                                                                                              |
| --------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `evidence.py`                           | `Evidence` schema: one policy section with tenant, version, dates, authority                              |
| `parser.py`                             | Reads `corpus/*.md` into `Evidence` objects, one per numbered section                                     |
| `lexical.py`, `dense.py`, `retrieve.py` | BM25, embeddings, hybrid search. `retrieve(query, as_of, tenant_id, k, mode)`                             |
| `fact.py`                               | `FactRecord` schema: one claim with its source and dependencies                                           |
| `ledger.py`                             | `FactLedger`: versions facts, invalidates dependents, expires facts, protects records from generated text |
| `packets.py`                            | `build_packet()`: role-specific context for support, sales, operations, finance                           |
| `adapters.py`                           | Converts M1's `Fact` (in `StepResult`) to `FactRecord` and back; `ingest_step_result()`                   |
| `reason_codes.py`                       | Maps M4's rejection messages to the policy section that explains them                                     |
| `integration_contract.md`               | Agreement with M4 (open items listed at the end)                                                          |

### Typical use

```python
from datetime import date
from knowledge.retrieve import retrieve
from knowledge.ledger import FactLedger, fact_from_evidence
from knowledge.packets import build_packet, Role

as_of = date(2026, 11, 30)
section = retrieve("What is the return window?", as_of)[0]

ledger = FactLedger()
fact, valid_until = fact_from_evidence(section, "Return window is 14 days")
ledger.add(fact, valid_until=valid_until)

packet = build_packet(ledger, Role.FINANCE,
                      constraints=["refund to original card"],
                      approvals=["approval:AP-7"])
```

Before reusing an older packet, call `packets.stale_for(packet, ledger)`. If it returns
any id, rebuild the packet.

### Tests

```bash
python3 -m pytest tests/m3 -q
python3 experiments/eval_retrieval.py --offline -v
```

## Routing supervision

`experiments/supervision/` contains the versioned supervision dataset and
feature pipeline for learned routing: candidate configurations are run on
scenario-family-grouped cases, outcomes are labelled with validated success,
cost and duration (including failures), and only decision-time state is used as
features. See `experiments/supervision/README.md` and the CLI in
`experiments/routing_supervision.py`. The implementation report is
`docs/routing-supervision-implementation.md`.
