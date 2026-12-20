---
doc_id: replenishment-policy
title: Replenishment Guideline
version: "1.0"
authority: guideline
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft
---

# Replenishment Guideline (Version 1.0)

## 1. Purpose
This guideline explains how the shop decides to order more stock from a supplier.

## 2. Shortage check
Operations compares current stock with the expected demand that sales provides, and lists the products that will run short.

## 3. Supplier facts
The supplier price and the delivery time are read from the current supplier records, not from earlier proposals.

## 4. Spending limit
Finance checks the proposed purchase against the spending limit before it is sent for approval.

## 5. Purchase orders
A purchase order is only simulated in the sandbox. It is created after approval under the approval policy.

## 6. Duplicate orders
The same purchase order must never be created twice.

## 7. Coverage days
Coverage days is the number of days of sales that the stock on hand should cover. This length is the business rule `coverage_days`.
Operations divides the available stock by the daily sales rate of the last 30 days to get the days left. A product needs restocking when its days left are fewer than the coverage days, or when its available stock is at or below its reorder point.
The planned order quantity brings the stock up to the larger of the reorder target and the coverage days of expected sales.

## 8. Restock plan and deferred lines
A restock plan covers every product that needs restocking, not only one. Its lines are sorted from the most urgent to the least urgent.
Lines are added while the running total stays within the spending limit. When a line would pass the limit, that line and every less urgent line are marked deferred. A deferred line creates no purchase proposal and its quantity is not reduced.
The manager approves the whole plan once. Only the lines that are not deferred are created after that approval.
