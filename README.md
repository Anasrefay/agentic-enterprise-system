# agentic-enterprise-system

A Multi-Agent AI System for Intelligent Business Operations, Decision-Making, and Controlled Execution.

## Quick start

Python 3.11+ is recommended.

### Windows (PowerShell)

```powershell
py -3.11 -m venv .venv
.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python -m pytest -q
python -m orchestration.cli.main --all
python -m evaluation.run
```

### macOS / Linux

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python -m pytest -q
python -m orchestration.cli.main --all
python -m evaluation.run
```

The offline CLI and tests do not require API keys. Live model checks require a
configured provider key in `.env`. Never commit `.env`.

If the CLI fails to import `langgraph`, activate the project virtual environment
and rerun `pip install -r requirements.txt`.

## Week 8 integration status

Workflow A is wired end-to-end for the deterministic offline refund scenario:
request identity -> planning and M2 routing decision -> M4 order/policy/refund
specialists -> exact-action approval gate -> idempotent refund commit -> domain
postcondition verification -> M3 fact-ledger ingestion -> JSONL trace. A separate
read-only database-state oracle is run immediately after a successful commit
and its result is included in the `commit_refund` output.

The built-in acceptance cases `SS-07` and `SS-06` demonstrate approved and
rejected approval paths. Run `python -m evaluation.run` to execute both cases
and check the independent oracle. The `approved=True` shortcut is only a
short-lived fixture for the offline `SS-07` demonstration; it is not a
production approval identity provider. Live model execution remains opt-in and
requires provider credentials. See [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md).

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
| `reason_codes.py`                       | Maps stable M4 reason codes to policy sections                                     |
| `integration_contract.md`               | M3/M4 interface contract and deferred cross-owner decisions                                                |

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
