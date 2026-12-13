# Routing supervision quality & coverage report — routing-supervision-v4

- Dataset version: `routing-supervision-v4`
- Content SHA-256: `88339aa7c564d22724ba6ac63b01802110862a29810526b1537bff286ede4e3b`
- Configured API keys per provider (counts only): {'openrouter': 4, 'groq': 4, 'gemini': 4}

## Tasks

- Catalog cases: 60 (single-shot 36, multi-step 2), in dataset: 38, families: 22
- Category distribution: {'analysis': 9, 'business_research': 7, 'planning': 6, 'query': 1, 'recovery': 5, 'risk_assessment': 5, 'verification': 5}
- Difficulty distribution: {'easy': 9, 'hard': 14, 'medium': 15}

## Records and labels

- Run-level records: 114 (true 39, false 0, unknown 75)
- Step-level records: 28 (true 0, false 0, unknown 28; complete-run steps 25, partial-run steps 3)
- By scenario type: {'multi_step': 6, 'single_shot': 108}
- By split: {'test': 18, 'train': 69, 'validation': 27}

## Coverage

```json
{
  "complete": false,
  "completed_by_candidate_config": {
    "high": 37,
    "low": 38,
    "medium": 38
  },
  "completed_by_category": {
    "analysis": 26,
    "business_research": 21,
    "planning": 18,
    "query": 3,
    "recovery": 15,
    "risk_assessment": 15,
    "verification": 15
  },
  "completed_by_difficulty": {
    "easy": 27,
    "hard": 41,
    "medium": 45
  },
  "completed_by_scenario_family": {
    "conflicting_information": 6,
    "customer_market_research": 12,
    "execution_audit": 3,
    "failure_recovery": 12,
    "financial_calculation": 21,
    "financial_control": 6,
    "financial_pipeline_workflow": 2,
    "launch_and_security_risk": 9,
    "query_factual": 3,
    "strategic_analysis": 6,
    "supplier_comparison_workflow": 3,
    "supplier_operations": 9,
    "workflow_planning": 21
  },
  "completed_by_scenario_type": {
    "multi_step": 5,
    "single_shot": 108
  },
  "expected_pairs": 180,
  "missing_by_scenario_type": {
    "multi_step": 31,
    "single_shot": 36
  },
  "missing_pairs": [
    [
      "M02",
      "high"
    ],
    [
      "M02",
      "low"
    ],
    [
      "M02",
      "medium"
    ],
    [
      "M03",
      "high"
    ],
    [
      "M03",
      "low"
    ],
    [
      "M03",
      "medium"
    ],
    [
      "M04",
      "high"
    ],
    [
      "M04",
      "low"
    ],
    [
      "M04",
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
      "low"
    ],
    [
      "M06",
      "medium"
    ],
    [
      "M07",
      "high"
    ],
    [
      "M07",
      "low"
    ],
    [
      "M07",
      "medium"
    ],
    [
      "M08",
      "high"
    ],
    [
      "M08",
      "low"
    ],
    [
      "M08",
      "medium"
    ],
    [
      "M09",
      "high"
    ],
    [
      "M09",
      "low"
    ],
    [
      "M09",
      "medium"
    ],
    [
      "M10",
      "high"
    ],
    [
      "M10",
      "low"
    ],
    [
      "M10",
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
    ],
    [
      "T32",
      "high"
    ],
    [
      "T32",
      "low"
    ],
    [
      "T32",
      "medium"
    ],
    [
      "T34",
      "high"
    ],
    [
      "T34",
      "low"
    ],
    [
      "T34",
      "medium"
    ],
    [
      "T37",
      "high"
    ],
    [
      "T37",
      "low"
    ],
    [
      "T37",
      "medium"
    ],
    [
      "T38",
      "high"
    ],
    [
      "T38",
      "low"
    ],
    [
      "T38",
      "medium"
    ],
    [
      "T39",
      "high"
    ],
    [
      "T39",
      "low"
    ],
    [
      "T39",
      "medium"
    ],
    [
      "T41",
      "high"
    ],
    [
      "T41",
      "low"
    ],
    [
      "T41",
      "medium"
    ],
    [
      "T42",
      "high"
    ],
    [
      "T42",
      "low"
    ],
    [
      "T42",
      "medium"
    ],
    [
      "T43",
      "high"
    ],
    [
      "T43",
      "low"
    ],
    [
      "T43",
      "medium"
    ],
    [
      "T44",
      "high"
    ],
    [
      "T44",
      "low"
    ],
    [
      "T44",
      "medium"
    ],
    [
      "T45",
      "high"
    ],
    [
      "T45",
      "low"
    ],
    [
      "T45",
      "medium"
    ],
    [
      "T46",
      "high"
    ],
    [
      "T46",
      "low"
    ],
    [
      "T46",
      "medium"
    ],
    [
      "T47",
      "high"
    ],
    [
      "T47",
      "low"
    ],
    [
      "T47",
      "medium"
    ]
  ],
  "observed_pairs": 113
}
```

## Infrastructure failures (excluded from ML labels)

- Excluded from run rows: 0 by category {}
- Operational log records: 3 (recovered 0, unresolved 3)

## Offline evaluation (Phase B)

- Historical corrections: [{'case_id': 'M05', 'config_id': 'high', 'corrected_failure_category': 'timeout', 'evaluated_at': '2026-12-13T17:36:16.240726+00:00', 'evaluator': 'timeout_correction_rule', 'evaluator_version': 'offline-evaluators-v1', 'original_failure_category': 'execution_failure', 'reason': 'DAG node timeout (provider slowness), not a model-quality failure', 'repeat_index': 0}]
- Evaluator registry: see report JSON `offline_evaluation` (tasks with status registered_no_observations had no historical observations to evaluate — e.g. T37; coverage, not omission)

## Cost

- Run records: measured 114, estimated 0, unavailable 0; total known $0.0
- Average cost per run (known-cost records): 0.0
- Per step (complete runs only): {'records': 25, 'measured': 25, 'estimated': 0, 'unavailable': 0, 'total_cost_usd': 0.0, 'total_known_cost_usd': 0.0, 'average_cost_usd': 0.0, 'average_known_cost_usd': 0.0}
- Scope: Run totals include every LLM call made for the run (executor steps for multi-step runs; planner/router/verifier calls only if they produced their own ModelResponse in the record). Step records are reported separately and never added to run totals.

## Warnings

- 1 historical record(s) reclassified by versioned correction (raw observations unchanged); see counts.historical_corrections.
- Incomplete coverage: 67 case/config pairs have no observation.
- 75 rows have validated_success=null (unknown): the call executed but no quality/structural evaluation was available.
