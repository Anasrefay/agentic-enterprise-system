---
doc_id: inventory-policy
title: Inventory Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1":
    - "purpose of inventory management policy"
    - "overview of stock checking reservation and return processes"
  "2":
    - "minimum allowed stock level"
    - "whether product stock can become negative"
    - "rejection of requests that would make stock negative"
  "3":
    - "inventory reservation for quotes"
    - "when stock is reserved for a quote"
    - "events that release or cancel a reservation"
    - "reservation behavior when a quote is accepted or cancelled"
    - "reservation validity"
  "4":
    - "what happens when requested quantity changes"
    - "cancellation of existing reservation after quantity changes"
    - "repreparing a quote with the new quantity"
  "5":
    - "when returned items are added back to stock"
    - "warehouse confirmation before returned items reenter inventory"
    - "condition checks for returned items before restocking"
  "6":
    - "when inventory availability is checked"
    - "source of current stock availability information"
    - "whether stock checks use current inventory records or earlier messages"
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
