# Workflow A Policy Matrix

| Tool | Allowed role | Tenant check | Approval | Main control |
|---|---|---|---|---|
| `get_order` | Support, Finance | Request tenant must match order tenant | No | Read-only |
| `check_return_policy` | Support, Finance | Request tenant must match order tenant | No | Active policy evidence required |
| `calculate_refund` | Finance | Request tenant must match order tenant | No | Positive quantities and returnable balance |
| `prepare_refund` | Finance | Request tenant must match order tenant | No | Captures order/policy versions and exact amount |
| `commit_refund` | Finance | Prepared tenant/order must match request | Yes | Exact-action approval, idempotency key, version guard |

Deny by default. A write is valid only when approval matches the prepared action hash, tenant,
policy version, order version, and expiry. Workflow A invariants: one committed refund per
idempotency key; committed amount equals the prepared Decimal total; order status and
operation status agree.
