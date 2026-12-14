# Business Workflow Specifications

## Workflow A — Refund assessment

- Initial state: an order exists in the tenant's seeded database and may be eligible, ineligible, or already refunded.
- Target state: either a blocked/rejected request with no unintended database change, or one committed refund with matching operation and order state.
- Policy predicates: order belongs to the request tenant; status is eligible; return window is active; policy evidence is current; requested quantities are positive and within the remaining returnable quantity.
- Tools: Support uses `get_order` and `check_return_policy`. Finance uses `calculate_refund`, `prepare_refund`, and `commit_refund`. Commit must be protected by exact-action approval and idempotency.

## Workflow B — Quote / reservation (later phase)

- Initial state: customer and product records exist; inventory may be available.
- Target state: quote is created and validated, with any reservation lifecycle managed separately.
- Policy predicates: tenant ownership, quote validity/expiry, available inventory, and idempotent reservation operations.
- Tools currently present: quote creation, quote retrieval, and quote validity checks. Reservation/release/cancel tools and end-to-end orchestration remain later-phase work.

## Workflow C — Replenishment (later phase)

- Initial state: tenant inventory and product records exist.
- Target state: a replenishment proposal is created and reviewed without bypassing approval controls.
- Policy predicates: tenant ownership, non-negative quantities, proposal state, and approval before any future purchasing write.
- Tools currently present: proposal creation, retrieval, and review. End-to-end orchestration and additional controls remain later-phase work.
