---
doc_id: refund-policy
title: Refund Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2025-01-01
effective_to: 2025-12-31
status: superseded by version 2.0
coverage:
  "1": []
  "2":
    - "refund eligibility conditions"
    - "eligible order statuses for refunds"
    - "ineligible order statuses for refunds"
    - "product returnability requirement"
  "3":
    - "return window duration in calendar days"
    - "number of days allowed to return an item"
    - "return window start date"
    - "calculation of return deadline from ordered_at"
    - "whether day 30 or day 31 is accepted"
  "4":
    - "refund amount calculation"
    - "whether the refund is the full amount paid for the order"
  "5":
    - "whether partial refunds are allowed"
    - "whether an order can be refunded partially"
    - "full refund or no refund rule"
  "6":
    - "automatic refund approval threshold"
    - "refunds that require approval"
    - "whether refunds above 100 require approval"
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

# Refund Policy (Version 1.0)

This version was replaced by Version 2.0 on 2026-01-01.

## 1. Purpose
This policy explains when a customer may receive a refund for an order and how a refund request is handled.

## 2. Eligible orders
A refund request can be accepted only if all of the following are true:
- The order status is `delivered`.
- The product is marked as returnable.
- The request is made inside the return window (see Section 3).

Orders with status `pending`, `shipped`, `cancelled` or `refunded` cannot be refunded.

## 3. Return window
The return window is 30 calendar days. This length is the business rule `return_window_days`.
The window is counted from the order date (`ordered_at`). The order day is day 0. This start is the business rule `return_window_start`.
A request made on day 30 is still accepted. A request made on day 31 or later is rejected.

## 4. Refund amount
The refund is always the full amount the customer paid for the order.

## 5. Partial refunds
Partial refunds are not allowed. An order is refunded in full or not at all.

## 6. Approval
A refund of 100 or less (in the order currency) is approved automatically. A refund above 100 must be approved before it is committed. This limit is the business rule `approval_threshold`.

## 7. Rejected requests
If a request is rejected, the reason (for example "outside the return window") and the policy version are recorded in the operations log. The order is not changed.

## 8. Duplicate requests
The same refund request must never be processed twice. A repeated request with the same idempotency key returns the result of the first one.
