---
doc_id: pickup-policy
title: Shop Pickup Policy
version: "1.0"
authority: official
tenant_id: T1
effective_from: 2026-02-01
effective_to:
status: draft
coverage:
  "1": []
  "2":
    - "whether customers can collect orders from the shop"
    - "collecting an order in person instead of waiting for delivery"
    - "shop pickup availability"
  "3":
    - "identification required when collecting an order"
    - "using the order number to collect an order"
  "4":
    - "order status after shop collection"
    - "when a collected order becomes delivered"
    - "recording delivered_at when an order is collected"
    - "delivery date recorded on the collection date"
  "5":
    - "return window start date for collected orders"
    - "when the return window starts after shop collection"
    - "relationship between collection date and refund policy return window"
---

# Shop Pickup Policy (Version 1.0)

This policy explains how customers of this shop can collect an order in person.

## 1. Purpose
This policy explains how customers of this shop can collect an order in person.

## 2. Collecting an order
A customer may collect an order from the shop instead of waiting for delivery.

## 3. Identification
The customer shows the order number when collecting.

## 4. Collected orders and the delivery date
When the customer collects the order, its status becomes `delivered` and the delivery date (`delivered_at`) is recorded.

## 5. Returns of collected orders
The return window of a collected order starts on the collection date, as set by the refund policy.
