---
doc_id: shipping-policy
title: Shipping and Delivery Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft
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