---
doc_id: glossary
title: Glossary
version: "1.0"
authority: guideline
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1":
    - "definition of a refund"
    - "meaning of refund in the order system"
    - "general conditions required before creating a refund"
  "2":
    - "definitions of order statuses"
    - "meaning of pending order status"
    - "meaning of shipped and delivered order statuses"
    - "meaning of partially_refunded and refunded statuses"
    - "meaning of cancelled order status"
  "3":
    - "definition of delivery date"
    - "meaning of delivered_at"
    - "when delivered_at is empty"
  "4":
    - "definition of return window"
    - "meaning of return_window_days"
    - "meaning of return_window_start"
    - "where to find the current return window values"
  "5":
    - "definition of partial refund"
    - "meaning of refunding only some items or quantities"
    - "general meaning of partial refund eligibility"
  "6":
    - "definition of approval"
    - "meaning of approval before an action is committed"
    - "general meaning of an action requiring approval"
  "7":
    - "definition of idempotency key"
    - "meaning of duplicate request prevention"
    - "behavior when a request is repeated with the same key"
  "8":
    - "definition of operations log"
    - "information recorded for accepted and rejected requests"
    - "meaning of recording policy version in the operations log"
  "9":
    - "definition of policy version"
    - "meaning of effective_from and effective_to"
    - "meaning of policy effective dates"
    - "relationship between newer and older policy versions"
  "10":
    - "definition of tenant"
    - "meaning of tenant_id"
    - "meaning of default tenant"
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
