---
doc_id: cancellation-policy
title: Order Cancellation Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft
---

# Order Cancellation Policy (Version 1.0)

## 1. Purpose
This policy explains when an order can be cancelled and what happens to the order when it is cancelled.

## 2. Orders that can be cancelled
An order can be cancelled only while its status is `pending`.

## 3. Orders that cannot be cancelled
An order with status `shipped`, `delivered`, `partially_refunded`, `refunded` or `cancelled` cannot be cancelled. After delivery, the customer may ask for a refund under the refund policy.

## 4. Effect of cancellation
When an order is cancelled, its status becomes `cancelled`. Any stock reserved for the order is released. A cancelled order cannot be refunded.

## 5. Duplicate requests
The same cancellation request must never be processed twice. A repeated request with the same idempotency key returns the result of the first one.