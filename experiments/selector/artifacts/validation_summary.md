# Selector comparison - validation split

8 cases (24 case x candidate rows). Success/cost are an offline replay of the real W6-8 runs.

| Policy | Success rate | Expected cost (USD) | Brier | ECE | Fallback rate | Mask rate |
|---|---|---|---|---|---|---|
| rule_based | 0.250 | 0.0000 | n/a | n/a | 0.000 | 0.042 |
| query_only_heuristic | 0.250 | 0.0000 | n/a | n/a | 0.000 | 0.042 |
| query_only_ml | 0.875 | 0.0000 | 0.226 | 0.194 | 0.000 | 0.042 |
| stepwise_ml | 0.875 | 0.0000 | 0.226 | 0.194 | 0.000 | 0.042 |

## Tuned on validation
```
{
  "query_only": {
    "lambda_c": 0.0,
    "tau_prob": 0.5,
    "tau_margin": 0.02,
    "lambda_is_degenerate": true,
    "calibration": "sigmoid_grouped_cv_3_folds"
  },
  "stepwise": {
    "lambda_c": 0.0,
    "tau_prob": 0.5,
    "tau_margin": 0.02,
    "lambda_is_degenerate": true,
    "calibration": "sigmoid_grouped_cv_3_folds"
  }
}
```

## Read this before quoting numbers

- These values come from the same split used to tune lambda/tau, so they are optimistic. The sealed test split is the unbiased check.
- Only 8 cases: a single case moves success rate by 12 points. Treat differences as indicative, not significant.
- On single-shot datasets without multi-step workflow state, `stepwise_ml` receives default initial progress features and therefore matches `query_only_ml`.
- Brier/ECE are over all (case, candidate) rows, with 5 uniform bins.
