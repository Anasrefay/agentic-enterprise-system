# Labeling + training cost ledger

| Stage | Calls | OK / failed | Tokens | Known API cost (USD) | Unknown-cost calls | Time (s) |
|---|---|---|---|---|---|---|
| W6-8 labeling (raw_runs.jsonl) | 90 | 53 / 37 | 70498 | 0.0000 | 37 | 778.3 |
| Other logged dev/benchmark calls | 73 | 71 / 2 | 82884 | 0.0000 | 2 | 651.19 |
| W9-12 training + calibration | 0 | - | 0 | 0.0000 | - | 11.33 |

**Grand total known API cost: $0.0000** (153382 tokens, supervision calls counted once).

## Cross-check
`usage_log.jsonl` logged 91 supervision calls vs 90 rows in `raw_runs.jsonl` (difference: 1). They describe the same runs and are not added twice.

## Notes
- All three models are `:free` OpenRouter tiers, so every known cost is $0.00. Runs that failed report no cost (unknown, not zero).
- Training makes no API calls: it is local scikit-learn on a few dozen rows.
- Training details: `{"wall_clock_s": 11.33, "api_calls": 0, "train_rows": 54, "validation_rows": 24, "modes_trained": ["query_only", "stepwise"], "frozen_mode": "stepwise"}`
