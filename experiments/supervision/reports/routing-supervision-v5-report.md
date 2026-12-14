# Routing supervision quality & coverage report — routing-supervision-v5

- Dataset version: `routing-supervision-v5`
- Content SHA-256: `826391ede9098bd3c7c9c63258453be67b82ae7836e6edf5c9b71deb3cedfd91`
- Configured API keys per provider (counts only): {'openrouter': 4, 'groq': 4, 'gemini': 4}

## Tasks

- Catalog cases: 60 (single-shot 48, multi-step 10), in dataset: 58, families: 22
- Category distribution: {'analysis': 13, 'business_research': 11, 'planning': 8, 'query': 1, 'recovery': 9, 'risk_assessment': 8, 'verification': 8}
- Difficulty distribution: {'easy': 12, 'hard': 24, 'medium': 22}

## Records and labels

- Run-level records: 170 (true 42, false 0, unknown 128)
- Step-level records: 111 (true 0, false 0, unknown 111; complete-run steps 108, partial-run steps 3)
- By scenario type: {'multi_step': 26, 'single_shot': 144}
- By split: {'test': 29, 'train': 105, 'validation': 36}

## Coverage

```json
{
  "complete": false,
  "completed_by_candidate_config": {
    "high": 55,
    "low": 58,
    "medium": 56
  },
  "completed_by_category": {
    "analysis": 38,
    "business_research": 31,
    "planning": 24,
    "query": 3,
    "recovery": 25,
    "risk_assessment": 24,
    "verification": 24
  },
  "completed_by_difficulty": {
    "easy": 36,
    "hard": 69,
    "medium": 64
  },
  "completed_by_scenario_family": {
    "conflicting_information": 9,
    "customer_analytics_workflow": 3,
    "customer_market_research": 15,
    "execution_audit": 6,
    "failure_recovery": 18,
    "financial_calculation": 24,
    "financial_control": 9,
    "financial_pipeline_workflow": 2,
    "incident_recovery_workflow": 1,
    "inventory_workflow": 3,
    "launch_and_security_risk": 15,
    "launch_pipeline_workflow": 3,
    "planning_pipeline_workflow": 3,
    "query_factual": 3,
    "refund_workflow": 3,
    "research_pipeline_workflow": 1,
    "strategic_analysis": 12,
    "supplier_comparison_workflow": 6,
    "supplier_operations": 9,
    "workflow_planning": 24
  },
  "completed_by_scenario_type": {
    "multi_step": 25,
    "single_shot": 144
  },
  "expected_pairs": 180,
  "missing_by_scenario_type": {
    "multi_step": 11
  },
  "missing_pairs": [
    [
      "M03",
      "high"
    ],
    [
      "M03",
      "medium"
    ],
    [
      "M05",
      "high"
    ],
    [
      "M06",
      "high"
    ],
    [
      "M06",
      "medium"
    ],
    [
      "M11",
      "high"
    ],
    [
      "M11",
      "low"
    ],
    [
      "M11",
      "medium"
    ],
    [
      "M12",
      "high"
    ],
    [
      "M12",
      "low"
    ],
    [
      "M12",
      "medium"
    ]
  ],
  "observed_pairs": 169
}
```

## Infrastructure failures (excluded from ML labels)

- Excluded from run rows: 10 by category {'rate_limit': 10}
- Operational log records: 22 (recovered 0, unresolved 22)

## Offline evaluation (Phase B)

- Historical corrections: [{'case_id': 'M05', 'config_id': 'high', 'corrected_failure_category': 'timeout', 'evaluated_at': '2026-12-13T18:36:33.306301+00:00', 'evaluator': 'timeout_correction_rule', 'evaluator_version': 'offline-evaluators-v1', 'original_failure_category': 'execution_failure', 'reason': 'DAG node timeout (provider slowness), not a model-quality failure', 'repeat_index': 0}]
- Evaluator registry: see report JSON `offline_evaluation` (tasks with status registered_no_observations had no historical observations to evaluate — e.g. T37; coverage, not omission)

## Cost

- Run records: measured 170, estimated 0, unavailable 0; total known $0.0
- Average cost per run (known-cost records): 0.0
- Per step (complete runs only): {'records': 108, 'measured': 108, 'estimated': 0, 'unavailable': 0, 'total_cost_usd': 0.0, 'total_known_cost_usd': 0.0, 'average_cost_usd': 0.0, 'average_known_cost_usd': 0.0}
- Scope: Run totals include every LLM call made for the run (executor steps for multi-step runs; planner/router/verifier calls only if they produced their own ModelResponse in the record). Step records are reported separately and never added to run totals.

## Warnings

- 1 historical record(s) reclassified by versioned correction (raw observations unchanged); see counts.historical_corrections.
- 10 infrastructure-interrupted attempts were excluded from ML rows (preserved in the operational log); they are not negative labels and the pairs remain resumable.
- Incomplete coverage: 11 case/config pairs have no observation.
- 128 rows have validated_success=null (unknown): the call executed but no quality/structural evaluation was available.
