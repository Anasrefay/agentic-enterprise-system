---
doc_id: inventory-policy
title: Inventory Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft
---

# Inventory Policy (Version 1.0)

## 1. Purpose
This policy explains how stock is checked, reserved and returned.

## 2. Stock levels
Stock of a product can never be below zero. A request that would make it negative is rejected.

## 3. Reservations
A reservation holds stock for a quote until the quote is accepted, cancelled or no longer valid.

## 4. Changed quantity
If the requested quantity changes, the existing reservation and quote are cancelled and prepared again with the new quantity.

## 5. Returned items
Returned items go back into stock only after the warehouse has confirmed their condition.

## 6. Stock checks
Availability is read from the inventory records at the time of the check, not taken from an earlier message.
