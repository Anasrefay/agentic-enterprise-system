---
doc_id: cancellation-policy
title: Order Cancellation Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1": []
  "2":
    - "orders eligible for cancellation"
    - "whether a pending order can be cancelled"
    - "order status required for cancellation"
  "3":
    - "orders that cannot be cancelled"
    - "whether shipped orders can be cancelled"
    - "whether delivered orders can be cancelled"
    - "cancellation restrictions for refunded or partially refunded orders"
    - "refund options after delivery"
  "4":
    - "effect of cancelling an order"
    - "order status after cancellation"
    - "whether a cancelled order can be refunded"
  "5":
    - "duplicate cancellation requests"
    - "cancellation idempotency key behavior"
    - "preventing the same cancellation from being processed twice"
    - "result returned for repeated cancellation requests"
---

# Order Cancellation Policy (Version 1.0)

## 1. Purpose
This policy explains when an order can be cancelled and what happens to the order when it is cancelled.

## 2. Orders that can be cancelled
An order can be cancelled only while its status is `pending`.

## 3. Orders that cannot be cancelled
An order with status `shipped`, `delivered`, `partially_refunded`, `refunded` or `cancelled` cannot be cancelled. After delivery, the customer may ask for a refund under the refund policy.

## 4. Effect of cancellation
When an order is cancelled, its status becomes `cancelled`. A cancelled order cannot be refunded.

## 5. Duplicate requests
The same cancellation request must never be processed twice. A repeated request with the same idempotency key returns the result of the first one.
