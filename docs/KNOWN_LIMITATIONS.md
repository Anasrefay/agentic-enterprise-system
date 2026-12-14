# Known Limitations — Week 8

## Verified implementation paths

- Workflow A has a deterministic offline path for refund assessment and commit.
- `commit_refund` is approval-gated. Approval validation binds the exact prepared
  action, tenant, policy version, order version, and expiry.
- The domain commit is idempotent and has a postcondition verifier.
- A separate database-state oracle checks the persisted order, refund, and
  operation rows after a successful commit. Its result is exposed in the workflow
  output and checked by `python -m evaluation.run`.
- Completed workflow facts are ingested into a tenant-scoped M3 ledger and trace
  events are exported as JSONL. Model-backed nodes build role-scoped M3 context
  packets and remain opt-in.
- CI runs the test suite, all offline CLI cases, and the Workflow A evaluation.

## Limits that remain explicit

- The `approved=True` path used by `SS-07` is a local demonstration fixture
  that creates a short-lived exact-action approval. A production deployment must
  replace it with an authenticated human approval service and durable identity.
- The optional live model node has not been live-tested with provider credentials.
  Its offline behavior and packet construction are covered by tests.
- The learned selector remains isolated from production workflow routing; the
  deterministic M2 routing adapter is used by the workflow.
- Workflows B (quote/reservation) and C (replenishment) are outside the Workflow A
  Week 8 end-to-end acceptance path.
- The full root test suite and CLI/evaluation commands must be run in an
  environment with the dependencies from `requirements.txt`, especially
  `langgraph`. The current review container did not have `langgraph` and could
  not download packages, so full orchestration execution was not verified here.

Do not describe the optional live model path or a production human-approval
service as complete until those external integrations have been configured and
validated.
