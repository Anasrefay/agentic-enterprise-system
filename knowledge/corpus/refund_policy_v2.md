---
doc_id: refund-policy
title: Refund Policy
version: "2.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1": []
  "2":
    - "refund eligibility conditions"
    - "eligible and ineligible order statuses for refunds"
    - "product returnability requirement"
    - "conditions required before accepting a refund"
  "3":
    - "return window duration in calendar days"
    - "number of days allowed to return an item"
    - "return window start date"
    - "calculation of return deadline from delivered_at"
    - "whether day 14 or day 15 is accepted"
  "4":
    - "refund amount calculation"
    - "item unit price multiplied by returned quantity"
    - "maximum refundable quantity"
    - "deduction of previously refunded quantities"
  "5":
    - "partial refunds"
    - "returning only some items from an order"
    - "order status after partial or complete refunds"
  "6":
    - "refund approval requirement"
    - "whether a refund can be executed without approval"
  "7":
    - "what happens when a refund request is rejected"
    - "recording refund rejection reasons"
    - "recording policy version in the operations log"
    - "whether a rejected refund changes the order"
  "8":
    - "duplicate refund requests"
    - "idempotency key behavior"
    - "preventing the same refund from being processed twice"
---

# Refund Policy (Version 2.0)

## 1. Purpose
This policy explains when a customer may receive a refund for an order and how a refund request is handled.

## 2. Eligible orders
A refund request can be accepted only if all of the following are true:
- The order status is `delivered` or `partially_refunded`.
- The product is marked as returnable.
- The request is made inside the return window (see Section 3).

Orders with status `pending`, `shipped`, `cancelled` or `refunded` cannot be refunded.

## 3. Return window
The return window is 14 calendar days. This length is the business rule `return_window_days`.
The window is counted from the delivery date of the order (`delivered_at`). The delivery day is day 0. This start is the business rule `return_window_start`.
A request made on day 14 is still accepted. A request made on day 15 or later is rejected.

## 4. Refund amount
The refund for an item is the unit price the customer paid, multiplied by the returned quantity.
The returned quantity cannot be more than the quantity bought minus the quantity already refunded.

## 5. Partial refunds
A customer may return only some items of an order. The order status becomes `partially_refunded` until every item has been refunded. After that it becomes `refunded`.

## 6. Approval
Every refund must be approved before it is committed. A refund that is not approved is not executed.

## 7. Rejected requests
If a request is rejected, the reason (for example "outside the return window") and the policy version are recorded in the operations log. The order is not changed.

## 8. Duplicate requests
The same refund request must never be processed twice. A repeated request with the same idempotency key returns the result of the first one.
