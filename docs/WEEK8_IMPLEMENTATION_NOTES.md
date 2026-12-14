# Week 8 implementation notes

## Workflow A integration

- Request schema v1.1 carries `tenant_id` and `actor_id`. Built-in offline cases
  use tenant `T1`, matching their seeded records.
- M2 routing decisions are applied to planned nodes. The optional model-backed
  node uses `RoutingPolicyAdapter` and an M3 role-scoped context packet; it is
  disabled unless a node explicitly sets `execution_mode="model"`.
- `commit_refund` is marked as a write node and requires approval. The graph
  validates the approval against the prepared action hash, tenant, policy
  version, order version, and expiry. The local `SS-07` fixture creates a
  short-lived exact-action approval; `SS-06` demonstrates denial.
- Refund preparation includes the order tenant. Commit rejects a prepared action
  whose tenant no longer matches the persisted order. The workflow also checks
  request tenant against the collected order before proceeding.
- Successful commits pass the domain postcondition verifier and the independent
  database-state oracle. The oracle result is included in the node output.
- Completed StepResults are ingested into a tenant-scoped M3 FactLedger with
  dependency fact IDs. Trace events are exported to JSONL.
- Policy summary and policy read nodes call M3 retrieval with the request tenant.
- The `RECORD_TABLES` allowlist is checked against SQLAlchemy metadata, and
  reason-code coverage is tested.
- `.github/workflows/week8.yml` runs pytest, all offline CLI cases, and
  `python -m evaluation.run`. The workflow file is no longer ignored by Git.

## Verification in this review environment

- 544 focused tests passed across evaluation, domain, M3, policy, M2, and
  selector suites after the final changes in this review package.
- `compileall` passed.
- Full `pytest -q`, CLI cases, and the evaluation runner could not be executed
  in this review container because `langgraph` is not installed and package
  downloads are unavailable. Run those commands in the project's configured
  virtual environment before treating the final package as fully verified.
