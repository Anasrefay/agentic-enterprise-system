---
doc_id: approval-policy
title: Approval Policy
version: "1.0"
authority: official
tenant_id: default
effective_from: 2026-01-01
effective_to:
status: draft

coverage:
  "1": []
  "2":
    - "actions that require approval"
    - "whether refunds need approval"
    - "whether replenishment purchase orders need approval"
    - "approval requirements before executing an action"
  "3":
    - "what an approval covers"
    - "approval scope for a specific order"
    - "items and quantities included in an approval"
    - "approved amount and exact action"
  "4":
    - "when an approval becomes invalid"
    - "whether an approval remains valid after an amount changes"
    - "whether changing items or quantities invalidates approval"
    - "whether changing order version invalidates approval"
    - "whether changing policy version invalidates approval"
    - "when a new approval is required"
  "5":
    - "who is authorized to approve an action"
    - "approver role requirement"
    - "same-tenant approval authorization"
    - "whether the agent that prepared an action can approve it"
  "6":
    - "what happens when approval is refused"
    - "whether a refused action is executed"
    - "whether the order changes after approval refusal"
  "7":
    - "information recorded for each approval"
    - "approver identity"
    - "approval timestamp"
    - "policy version recorded with approval"

---

# Approval Policy (Version 1.0)

## 1. Purpose
This policy explains when an action needs approval and what an approval covers.

## 2. Actions that need approval
Every refund needs approval before it is committed. Every purchase order proposed by the replenishment process also needs approval.

## 3. Exact action
An approval covers only the exact action shown to the approver: the order, the items, the quantities and the amount.

## 4. When an approval stops being valid
An approval becomes invalid when the amount, the items, the quantities, the order version or the policy version changes after it was given. A new approval is then required.

## 5. Who can approve
Only a person with the approver role for the same tenant can approve. The agent that prepared an action cannot approve it.

## 6. Refused approval
If the approver refuses, the action is not executed and the order is not changed.

## 7. Records
The approver, the time and the policy version are stored with every approval.
