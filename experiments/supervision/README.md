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
| `datasets/<version>/rows.jsonl` | Built supervision rows. |
| `datasets/<version>/manifest.json` | Provenance, counts, label policy, split policy and content hash. |
| `datasets/<version>/feature_schema.json` | Raw feature allowlist, vector encoding order and forbidden fields. |
| `datasets/<version>/family_splits.json` | The exact family → split assignment for that version. |
| `experiments/routing_supervision.py` | CLI for `run`, `build` and `verify`. |

The implementation lives in `routing/supervision/`.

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
The 37 failures are provider rate-limit errors recorded with measured
durations; they are intentional negative examples, not missing data.

| Config | Rows | Validated success | Success rate | Failures | Avg duration |
|---|---|---|---|---|---|
| `low` | 30 | 30 | 1.00 | 0 | 4973 ms |
| `medium` | 30 | 13 | 0.43 | 17 | 9078 ms |
| `high` | 30 | 10 | 0.33 | 20 | 11892 ms |

The failure rate reflects free-tier rate limiting during the run, so these
counts describe the collected sample, not intrinsic model quality. Resume mode
(the default) skips pairs that already have a successful observation and retries
failed pairs, so rerunning the same command later collects fresh attempts.
Rebuild a new version afterwards; the newest observation per
`(case, config, repeat)` wins.

## Label design

The label policy version is recorded in the manifest.

| Label | Definition |
|---|---|
| `execution_success` | The call returned a non-empty response without raising. |
| `validation_status` | Normalised evaluation result: `pass`, `fail`, `pending` or `not_evaluated`. |
| `validated_success` | `execution_success` **and** the evaluation did not fail. Explicit evaluation wins. If evaluation is missing, the row records `validation_basis="execution_only"` rather than pretending quality was checked. |
| `duration_ms` | Measured wall-clock duration for successes **and** failures. |
| `cost_usd` | Provider-reported cost; `None` plus `cost_known=false` when unavailable. |

Failures keep their duration and error metadata. They are never silently
dropped or imputed as cheap successes. Failed calls record
`validation_basis="execution_failure"`; successful calls without a quality
evaluation record `validation_basis="execution_only"`.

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
