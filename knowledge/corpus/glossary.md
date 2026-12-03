---
doc_id: glossary
title: Glossary
version: "1.0"
authority: guideline
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft
---

# Glossary

## 1. Refund
Money returned to a customer for one or more items of a delivered order. A refund is created only after the checks in the refund policy pass and the required approval is given.

## 2. Order status
The current stage of an order. The values are:
- `pending`: the order was placed but has not shipped.
- `shipped`: the order left the warehouse but has not been delivered.
- `delivered`: the customer received the order.
- `partially_refunded`: some items or quantities of the order were refunded.
- `refunded`: everything in the order was refunded.
- `cancelled`: the order was cancelled.

## 3. Delivery date
The date the customer received the order, stored as `delivered_at`. It is empty until the order is delivered.

## 4. Return window
The number of days after a start date during which a customer may ask for a refund. Its length and its start are set by the business rules `return_window_days` and `return_window_start`. See the refund policy for the current values.

## 5. Partial refund
A refund for only some items, or only part of the quantity, of an order. Whether partial refunds are allowed depends on the policy version in force.

## 6. Approval
A decision, given before an action is committed, that the action may go ahead. Without approval the action is not executed.

## 7. Idempotency key
A unique value sent with a request so the same request is never processed twice. If a request is repeated with the same key, the result of the first request is returned.

## 8. Operations log
The record of every request, accepted or rejected. Each entry stores the status, the reason, the dates and the policy version that was used.

## 9. Policy version and effective dates
Every policy document has a version and the dates between which it is in force (`effective_from` and `effective_to`). A document with no end date is still in force. A newer version replaces an older one from its start date.

## 10. Tenant
The shop or company that a record belongs to, stored as `tenant_id`. While there is only one shop, every record uses the value `default`.

## 11. Reconciliation
Checking that the ledger and the invoice agree with each other after a refund, so the money recorded in both places is the same.