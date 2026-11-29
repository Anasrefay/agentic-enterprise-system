# Routing comparison summary

Generated from `experiments/routing_comparison_full.jsonl`.

## Overall

- Status: **INCOMPLETE RUN**
- Source rows: **64** (62 success, 2 failed)
- Expected rows for a complete run: **90** (30 tasks x 3 methods)
- Averages and cost are computed from successful rows only; failures are listed separately.

## Per-method results

| Method | Rows | Unique tasks | Success rate | Avg latency (ms) | Avg tokens | Cost (USD) | Failures |
|---|---:|---:|---:|---:|---:|---:|---:|
| fixed | 30 | 30 | 30/30 (100.0%) | 4379.69 | 1249.47 | 0.0000 | 0 |
| rule_based | 30 | 30 | 28/30 (93.3%) | 15787.60 | 1291.71 | 0.0000 | 2 |
| query_only | 4 | 4 | 4/4 (100.0%) | 8940.88 | 1583.00 | 0.0000 | 0 |

## Incomplete run details

- `fixed`: 30/30 unique task rows present
- `rule_based`: 30/30 unique task rows present
- `query_only`: 4/30 unique task rows present; missing 26: T05, T06, T07, T08, T09, T10, T11, T12 ...

## Failures

- `rule_based` / `T20` on `high`: Model call failed for 'high' (openrouter/nvidia/nemotron-3-ultra-550b-a55b:free): litellm.RateLimitError: RateLimitError: OpenrouterException - {"error":{"message":"Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 fre...
- `rule_based` / `T21` on `high`: Model call failed for 'high' (openrouter/nvidia/nemotron-3-ultra-550b-a55b:free): litellm.RateLimitError: RateLimitError: OpenrouterException - {"error":{"message":"Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 fre...

## Known limitation

- Rule-based routing maps task difficulty (`easy`/`medium`/`hard`) directly to risk (`low`/`medium`/`high`) via `DIFFICULTY_TO_RISK` in `experiments/run_routing_benchmark.py`. This proxy is intentionally unchanged and may not reflect true task risk.
