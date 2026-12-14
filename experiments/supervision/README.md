# Routing supervision

This directory holds the versioned supervision data for learned routing.

The goal is to turn *observed* routing runs into a dataset that answers:

> Given only the state available before a routing decision, which candidate
> configuration should be chosen, and what did success, cost and duration look
> like when each candidate was actually tried?

A run is a `(training case, candidate configuration)` attempt. Failed attempts
are first-class rows, not missing data.

## Layout

| Path | What it is |
|---|---|
| `candidate_configs.yaml` | Versioned candidate set (`low`, `medium`, `high`) resolved through `configs/models.yaml`. |
| `scenario_families.yaml` | Partition of all 30 dev tasks into scenario families used for grouped splitting. |
| `raw_runs.jsonl` | Append-only ledger of live run observations (successes and failures, with measured duration). |
| `raw_steps.jsonl` | Append-only ledger of step-level records (one per real routing decision in a multi-step run). |
| `operational_log.jsonl` | Infrastructure-only attempt log (rate limits, invalid/quota keys, outages). Never used as ML labels. |
| `datasets/<version>/rows.jsonl` | Built run-level supervision rows. |
| `datasets/<version>/step_rows.jsonl` | Built step-level supervision rows (when `--steps` was passed). |
| `datasets/<version>/manifest.json` | Provenance, counts, label policy, split policy and content hash. |
| `datasets/<version>/feature_schema.json` | Raw feature allowlist, vector encoding order and forbidden fields. |
| `datasets/<version>/family_splits.json` | The exact family → split assignment for that version. |
| `experiments/routing_supervision.py` | CLI for `run`, `build` and `verify`. |

The implementation lives in `routing/supervision/`. API key rotation lives in
`routing/model_adapter.py` (`ProviderKeyPool`); error classification in
`routing/provider_errors.py`; cost aggregation in
`routing/supervision/costing.py` with the versioned price table in
`configs/pricing.yaml`.

## API key rotation and failure separation (v3)

Keys are loaded from `.env` per provider (OpenRouter 4, Groq 4, Gemini 4 —
counts only; values are never logged, stored in records, or printed). Pools
are strictly per provider and thread-safe. On 429 the same key is retried a
bounded number of times respecting `Retry-After` (capped); only then is the
key parked and the same model retried with the next key of the same
provider. Quota/credit exhaustion parks the key for a long cooldown and
rotates immediately; 401 parks the key as invalid; 5xx/network/timeout use
bounded exponential backoff with jitter then rotate; 400 is never retried.
If all keys are cooling down, the caller waits once (bounded) for the
earliest expiry, otherwise raises `ProviderUnavailableError`
(infrastructure, with retry metadata preserved) — the batch keeps going and
the pair stays resumable. Candidate model/provider identity never changes
mid-evaluation.

Infrastructure failures (rate limit, invalid key, quota, outage, network,
timeout, model unavailable) are written to `operational_log.jsonl` and
**excluded from ML rows** — they are not negative labels. Genuine execution
failures stay in the data. Resume mode therefore retries only
infrastructure-interrupted pairs and never duplicates completed evaluations.

## Quick start

Run the candidate configurations on a pilot set:

```bash
python experiments/routing_supervision.py run \
  --cases T02,T03,T05,T06,T09,T12,T16,T19,T24,T26 \
  --configs low,medium,high --delay 2 --timeout 120 --batch-id supervision-v1
```

`--timeout` turns a hung provider call into a normal failed observation with
the measured elapsed duration, so one bad call cannot stall the whole batch.

Build a versioned dataset. Pass `--lock-splits-from` to keep families in the
split they already had in an earlier version:

```bash
python experiments/routing_supervision.py build \
  --version routing-supervision-v2 \
  --observations experiments/supervision/raw_runs.jsonl \
  --lock-splits-from experiments/supervision/datasets/routing-supervision-v1/manifest.json
```

Build v3 (expanded catalog, locked v2 splits, step-level rows, incomplete
coverage tolerated because unexecuted pairs stay resumable):

```bash
python experiments/routing_supervision.py build \
  --version routing-supervision-v3 \
  --observations experiments/supervision/raw_runs.jsonl \
  --steps experiments/supervision/raw_steps.jsonl \
  --all-cases --allow-incomplete \
  --lock-splits-from experiments/supervision/datasets/routing-supervision-v2/manifest.json
```

Resume the remaining evaluations (skips completed pairs, retries only
infrastructure failures; `--spend-cap-usd` stops the batch cleanly):

```bash
python experiments/routing_supervision.py run \
  --configs low,medium,high --delay 2 --timeout 120 \
  --batch-id supervision-v3-resume --spend-cap-usd 5
```

Generate the quality/coverage/cost report:

```bash
python experiments/routing_supervision.py report \
  --dataset experiments/supervision/datasets/routing-supervision-v3 \
  --ops experiments/supervision/operational_log.jsonl \
  --out experiments/supervision/reports --name routing-supervision-v3
```

Verify leakage, grouping and manifest integrity:

```bash
python experiments/routing_supervision.py verify \
  --dataset experiments/supervision/datasets/routing-supervision-v2
```

Run the tests:

```bash
python -m pytest tests/supervision -q
```

## Produced versions

| Version | Cases | Configs | Rows | Successes | Failures | Coverage |
|---|---|---|---|---|---|---|
| `routing-supervision-v1` | 10 (one per family) | 3 | 30 | 30 | 0 | complete |
| `routing-supervision-v2` | 30 (all training cases) | 3 | 90 | 53 | 37 | complete |

v2 uses the same family assignments as v1 (checked in `family_splits.json`).

> **Correction in v3:** the 37 v2 "failures" are all provider rate-limit
> (HTTP 429) responses. Under the v2 label policy they were recorded as
> negative examples, which conflates infrastructure with model quality.
> In v3 they are reclassified as infrastructure interruptions: excluded
> from ML rows, preserved in `operational_log.jsonl`, and retried on
> resume. Do not train on v2's negative labels for those pairs.

## v3 expansion (catalog: 60 tasks)

18 generated single-shot tasks (T31–T48, `source_kind: generated`) and 12
generated multi-step workflows (M01–M12) were added to
`experiments/dev_tasks.yaml`; T01–T30 are unchanged. New single-shot cases
join existing families (inheriting their locked v2 splits); multi-step cases
form new families whose splits are assigned deterministically in v3.
Deterministic tasks carry `verify_contains` structural checks; open-ended
tasks intentionally have none, so their labels remain `null` (unknown)
rather than invented. Multi-step workflows are real `Plan` DAGs executed by
the orchestration `Executor`; each executed node yields one step record in
`raw_steps.jsonl` with pre-decision features captured before it ran.

| Config | Rows | Validated success | Success rate | Failures | Avg duration |
|---|---|---|---|---|---|
| `low` | 30 | 30 | 1.00 | 0 | 4973 ms |
| `medium` | 30 | 13 | 0.43 | 17 | 9078 ms |
| `high` | 30 | 10 | 0.33 | 20 | 11892 ms |

The failure rate reflects free-tier rate limiting during the run, so these
counts describe the collected sample, not intrinsic model quality. Resume mode
(the default) skips pairs that already have a completed evaluation and retries
only infrastructure-interrupted pairs, so rerunning the same command later
collects fresh attempts. Rebuild a new version afterwards; for each
`(case, config, repeat)` the newest *genuine* observation wins, and an
infrastructure attempt never erases a completed evaluation.

## Label design (policy v2)

The label policy version is recorded in the manifest.

| Label | Definition |
|---|---|
| `execution_success` | The call returned a non-empty response without raising. |
| `validation_status` | Normalised evaluation result: `pass`, `fail`, `pending` or `not_evaluated`. |
| `validated_success` | `true` only with an explicit (non-structural) evaluation pass; `false` for evaluation failure or genuine execution failure; **`null` (unknown)** for unaudited successes and infrastructure interruptions. Execution status is never converted into verified business success automatically. |
| `execution_status` | `success` / `failed` / `infrastructure_interrupted` — kept distinct from both labels below. |
| `structural_pass` | Result of a deterministic substring (`verify_contains`) check, or `null` when no such check ran. A structural pass is **not** verified correctness. |
| `infrastructure_failure` | True when the attempt was interrupted by rate limit / invalid key / quota / outage / network / timeout. Such records are excluded from rows and live in `operational_log.jsonl`. |
| `duration_ms` | Measured wall-clock duration for successes **and** failures. |
| `cost_usd` / `cost_status` | Provider-reported cost (`measured`), table-estimated cost (`estimated`, from `configs/pricing.yaml`), or `None` (`unavailable`). Missing is never treated as zero. |

Genuine execution failures keep their duration and error metadata and remain
negative labels. Infrastructure attempts keep their partial traces: completed
steps of an interrupted multi-step run stay in `raw_steps.jsonl` with
`run_complete=false` and appear in step rows flagged as partial.

## Feature design (no leakage)

Only state available at decision time is allowed:

* request text (length, word/line/question counts, read-style flag),
* caller-supplied `category` and `difficulty`,
* the query-only analyser's text-derived intent, inferred category and risk level.

The following are explicitly **forbidden** as features: case/task id, scenario
family, split, candidate/config id, model alias, method, policy version, reason,
status, response, error, evaluation, expected checks, latency, duration, cost,
tokens and timestamps.

`feature_schema.json` stores the allowlist and the fixed encoding order. The
encoding vocabulary is static, so it cannot leak validation/test information
into training. `verify` re-checks every stored row.

## Grouped splitting

`scenario_families.yaml` groups related scenarios, including cross-category
variants such as calculation + verification or payment authorization + payment
timeout recovery. `grouped_split` assigns **whole families** to one of
`train`, `validation` or `test`. No family may span two splits.

The family assignment is deterministic for a given `--seed` and can be locked
from a previous manifest so that new cases in an existing family inherit its
split:

```bash
python experiments/routing_supervision.py build \
  --version routing-supervision-v2 \
  --observations experiments/supervision/raw_runs.jsonl \
  --lock-splits-from experiments/supervision/datasets/routing-supervision-v1/manifest.json
```

## Step-level records

Each multi-step node that actually executes produces one step record with
the original query, `run_id`/`task_id`, node id, dependencies, step type,
the candidate forced for that run, pre-decision features (the 35 query
features plus workflow progress: step index, verified-milestone ratio,
dependency counts, remaining budget/steps, recent verification failures),
actual outcome, verification result (`null` unless a structural check ran),
duration and cost. Step costs sum into their run record exactly once;
aggregation reports run totals and step totals separately to avoid double
counting. Step rows inherit their case's grouped split, so train/test
leakage checks cover both levels.

## Dataset row

```json
{
  "dataset_version": "routing-supervision-v1",
  "dataset_schema_version": "routing-supervision-dataset-v1",
  "row_id": "T02::low::r0",
  "case_id": "T02",
  "family": "customer_market_research",
  "split": "train",
  "config_id": "low",
  "model_alias": "low",
  "repeat_index": 0,
  "features": {"category": "business_research", "...": "..."},
  "feature_vector": [0.0, 1.0, "..."],
  "labels": {
    "validated_success": true,
    "duration_ms": 5794.65,
    "cost_usd": 0.0,
    "cost_known": true,
    "validation_basis": "execution_only",
    "...": "..."
  },
  "provenance": {"source": "experiments/supervision/raw_runs.jsonl", "...": "..."}
}
```

`case_id`, `family` and `split` are identifiers for grouping and audit. They are
not part of `features` and must not be fed to a model.

## Versioning rules

* A version directory is immutable by convention. Rebuilding an existing
  version requires `--force` and changes the content hash.
* `manifest.json` records source file hashes, case catalog, family map,
  candidate set/model config hashes, expected model names, feature/label/split
  policy versions, coverage, per-config summary, warnings and the SHA-256 of
  `rows.jsonl`.
* If an imported observation came from a model that no longer matches the
  current alias in `configs/models.yaml`, the manifest records a
  `model_mismatches` warning instead of silently mixing versions.
* Keep the raw run ledger under version control or in durable storage; the
  dataset can then be rebuilt without re-calling any model.

## Historical data

`build --observations` accepts the legacy `experiments/benchmark_results.jsonl`
and `experiments/routing_comparison_full.jsonl` formats as well as native
`raw_runs.jsonl` rows. Legacy records are normalised to the same observation
schema, and the newest observation per `(case, config, repeat)` wins. Legacy
failure rows that never measured latency are built with an explicit unknown
duration warning; new runs always record it.


## v5 dataset card and known label limits

The v5 dataset contains **170 run-level rows**. Of these, **128 rows are
`validated_unknown`** and 42 are validated successes. All 111 step-level rows
are currently `validated_unknown`. **10 rate-limited attempts were excluded**
from the dataset and retained in the infrastructure/operational ledger rather
than treated as model failures. These limits mean v5 is useful for pipeline
and schema validation, but its labels are not sufficient to claim a reliable
learned routing policy.

The frozen selector is not wired into runtime routing. Its manifest currently
records `feature_mode: stepwise` with dataset `routing-supervision-v2`, while
that dataset directory has no `step_rows.jsonl` (step rows first appear in
later dataset versions). Confirm the exact training inputs and scikit-learn
serialization version before retraining or relying on this artifact.
