---
doc_id: cancellation-policy
title: Order Cancellation Policy
version: "0.9"
authority: official
tenant_id: default
effective_from: 2025-01-01
effective_to: 2025-12-31
status: superseded by version 1.0
coverage:
  "1": []
  "2":
    - "orders eligible for cancellation"
    - "whether pending orders can be cancelled"
    - "whether shipped orders can be cancelled"
  "3":
    - "effect of cancelling an order"
    - "order status after cancellation"
    - "whether a cancelled order can be refunded"
  "4":
    - "duplicate cancellation requests"
    - "cancellation idempotency behavior"
    - "preventing the same cancellation request from being processed twice"
---

# Order Cancellation Policy (Version 0.9)

This version was replaced by Version 1.0 on 2026-01-01.

## 1. Purpose
This policy explains when an order can be cancelled and what happens to the order when it is cancelled.

## 2. Orders that can be cancelled
An order can be cancelled while its status is `pending` or `shipped`.

## 3. Effect of cancellation
When an order is cancelled, its status becomes `cancelled`. A cancelled order cannot be refunded.

## 4. Duplicate requests
The same cancellation request must never be processed twice.
