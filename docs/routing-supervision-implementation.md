# Routing supervision implementation (W6–8 improvements)

This document describes the supervision pipeline in
`experiments/supervision/` and the v3 improvements for key rotation,
infrastructure/execution failure separation, scenario expansion, multi-step
collection, and cost measurement. For day-to-day commands see
`experiments/supervision/README.md`.

## Architecture (unchanged core)

- Cases: `experiments/dev_tasks.yaml` tasks joined with scenario families
  from `experiments/supervision/scenario_families.yaml` (now 60 tasks,
  22 families, 12 of them multi-step).
- Candidates: model tiers in `configs/models.yaml` via
  `candidate_configs.yaml` (`low`/`medium`/`high`, OpenRouter). Candidate
  identity (provider/model) never changes mid-evaluation.
- Runner: `routing/supervision/runner.py` appends every attempt to
  `raw_runs.jsonl`; multi-step runs go through the real orchestration
  `Executor` + `Plan` DAG (`routing/supervision/multistep.py`) and append
  one record per executed node to `raw_steps.jsonl`.
- Build: `routing/supervision/pipeline.py` produces versioned datasets with
  family-grouped splits, decision-time-only features, and a content hash.

## Key rotation (`routing/model_adapter.py`)

`ProviderKeyPool` loads keys from `.env` per provider (OpenRouter, Groq,
Gemini; values never logged/stored/printed), is thread-safe, keeps pools
strictly separate, and parks keys with per-key cooldowns. Classification
(`routing/provider_errors.py`): 429 → bounded same-key retries respecting
`Retry-After` (capped), then park and rotate within the same provider;
quota/credits → long park and rotate immediately; 401 → park as invalid;
5xx/network/timeout → bounded backoff with jitter, then rotate; 400 →
never retried. If all keys are cooling, the caller waits once (bounded)
for the earliest expiry. Exhaustion raises `ProviderUnavailableError`
(infrastructure, retry metadata preserved) — the batch continues and the
pair remains resumable. Multi-step step records (schema v2) persist the
exact prompt and step output, secret-redacted; sinks are derived from the
plan DAG, and DAG-level node timeouts are recorded as infrastructure steps.

## Failure separation

Infrastructure failures (rate limit, invalid key, quota, outage, network,
timeout, model unavailable) are appended to `operational_log.jsonl`
(attempt/run/task/candidate/provider/model/category/http_status/retries/
timestamp/recovery) and excluded from ML rows. Genuine execution failures
(invalid tool arguments, workflow/business/verification failures) remain
labels. Labels are `true` (explicit verified pass), `false` (verified/genuine
failure), or `null` (unknown); `execution_status` and `structural_pass`
(substring checks) are reported separately and never imply `validated_success`. The 37 historical v1/v2 rate-limit failures
were reclassified accordingly; v2's negative labels for those pairs must
not be trained on.

## Cost

Per-call token usage (input/output/cached/total) and cost are captured on
every `ModelResponse`. Provider `response_cost` is `measured`; otherwise the
versioned table in `configs/pricing.yaml` (`pricing-2026-12-13`) yields
`estimated`; otherwise `unavailable` with `null` cost. Run, step, candidate,
provider/model and scenario aggregates are reported by the `report` CLI
command without double counting step costs.

## Splits and leakage

All records of a scenario family — every candidate evaluation of a task and
every step of a run — share one split. v1/v2 family assignments are locked
in v3 (`--lock-splits-from`); new families are assigned deterministically
with the existing seed/ratios. `verify` re-checks hash, feature schema,
grouping, step splits, and absence of infrastructure rows.
