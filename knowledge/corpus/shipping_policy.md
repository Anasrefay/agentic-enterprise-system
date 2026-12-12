---
doc_id: shipping-policy
title: Shipping and Delivery Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1": []
  "2":
    - "order lifecycle stages"
    - "meaning and sequence of pending, shipped, and delivered statuses"
    - "whether an order can move back to an earlier status"
  "3":
    - "meaning of shipped order status"
    - "when an order is considered shipped"
    - "whether shipped orders can be cancelled"
    - "whether shipped orders can be refunded"
    - "what happens to an order while it is shipped"
  "4":
    - "when an order becomes delivered"
    - "when the delivery date is recorded"
    - "meaning of delivered_at"
    - "start date of the return window"
    - "relationship between delivery date and return eligibility"
  "5":
    - "orders that have not been delivered"
    - "whether an undelivered order has a delivery date"
    - "refund eligibility before delivery"
    - "why refund requests are rejected before delivery"

---

# Shipping and Delivery Policy (Version 1.0)

## 1. Purpose
This policy explains the stages an order goes through from placement to delivery, and what each stage means for cancellations and refunds.

## 2. Order stages
An order moves through these stages in order: `pending`, then `shipped`, then `delivered`. An order cannot go back to an earlier stage.

## 3. Shipped orders
An order is `shipped` when it has left the warehouse but has not been delivered. A shipped order cannot be cancelled and cannot be refunded. It stays `shipped` until its delivery is recorded.

## 4. Delivered orders
An order becomes `delivered` when the customer receives it. At that moment the delivery date (`delivered_at`) is recorded. The delivery date is the start of the return window, as set by the business rule `return_window_start` in the refund policy.

## 5. Orders that are not yet delivered
Until an order is `delivered`, it has no delivery date. A refund request for such an order is rejected, because the return window has not started.
