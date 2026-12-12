# Integration Contract: Knowledge & Policy Evidence and Business Data & Tools

**Status:** Draft for review by Business Data & Tools  
**Written by:** Knowledge & Policy Evidence  
**Based on:** Business Data & Tools implementation on `origin/main` (commit `06fac56`) and the Knowledge & Policy Evidence branch `m3-knowledge`.

## 1. Purpose and Labels

This contract defines how policy evidence and business records connect without being mixed. Every statement carries a label:

- **[Confirmed]:** True in the code or files as they exist today.
- **[Proposed]:** A suggestion from Knowledge & Policy Evidence, not yet agreed.
- **[Open]:** A question that needs an answer before it can become part of the contract.

## 2. Separation Rule

- **[Confirmed]** Policy text and its metadata live in `knowledge/` (Knowledge & Policy Evidence). Business records live in `domain/` (Business Data & Tools' SQLite database).
- **[Proposed]** A policy is never stored as a database row, and a business record is never written into a policy document. The two sides meet only through identifiers (Section 3).
- **[Proposed]** If a policy document and a business rule disagree, the business rule in the code is treated as the current implementation, and the policy document is flagged for correction.

## 3. Identifiers

- **[Confirmed]** A piece of policy evidence has an `evidence_id` (`knowledge/evidence.py`).
- **[Proposed]** Evidence ID format: `doc_id:version:section_id`, for example `refund-policy:2.0:3`.
- **[Proposed]** A business record is referenced as `table:id`, for example `orders:ORD-1001` or `order_items:OI-1`.
- **[Confirmed]** A `FactRecord` (`knowledge/fact.py`) has `source_type` (`evidence`, `record`, or `step`) and `source_ref`.
- **[Proposed]** `source_ref` holds the evidence ID for evidence, the `table:id` text for a business record, and the plan node ID for a workflow step.

## 4. Where Policy Evidence Identifiers Live in Business Data

- **[Confirmed]** `operations` and `refunds` each have a `policy_version` column. `operations` also has an `evidence_ids` text column.
- **[Confirmed]** Today, `commit_refund` (`domain/tools/refund.py`) fills `operations.evidence_ids` with the order item IDs of the refund. The `refund_items` table already stores the same information.
- **[Proposed]** `evidence_ids` should hold a JSON list of policy evidence IDs, for example `["refund-policy:2.0:3"]`. The caller passes this list to `prepare_refund` and `commit_refund` as an optional argument.
- **[Open]** Business Data & Tools must agree to this change, and Orchestration & Planning must agree that it will pass the evidence ID list to the business tools.

## 5. Shared Vocabulary

| Topic | Value | Label |
|---|---|---|
| Return window length | 14 days (`return_window_days`) | [Confirmed] in the business data seed and refund policy 2.0, Section 3 |
| Return window start | `delivered_at` (`return_window_start`). Day 14 is accepted; day 15 is rejected | [Confirmed] in both |
| Rules start date | 2026-01-01 | [Confirmed] in both |
| Order statuses | `pending`, `shipped`, `delivered`, `partially_refunded`, `refunded`, `cancelled` | [Proposed]. The current business data seed uses `processing` for one order. [Open] |
| Policy version labels | The current refund policy is `2.0`, and the expired version is `1.0`. Business rules currently use `v1` | [Open]. Proposed: Business Data & Tools uses the document version, `2.0` |
| Tenant | Policy documents use `default`. The business data seed uses `T1` and `T2`. `business_rules` has no tenant column | [Proposed] `default` means shared by all tenants. [Open] |
| Dates | ISO format, `YYYY-MM-DD` | [Confirmed] in the business tools |
| Money | Decimal strings such as `"250.00"` | [Confirmed] in the business models |
| Today's date | Business Data & Tools uses `SANDBOX_TODAY` (`2026-11-30`) as the default for its checks | [Confirmed]. [Proposed] The same date is passed to `retrieve` as `as_of` |

## 6. Ownership of Values

- **[Confirmed]** `business_rules` (Business Data & Tools) holds the numeric values: `return_window_days` and `return_window_start`.
- **[Confirmed]** The policy documents in `knowledge/corpus/` (Knowledge & Policy Evidence) hold the policy text.
- **[Proposed]** A test compares the two: for each rule in `business_rules`, the active policy document must state the same value. The proposed test is `tests/m3/test_rules_match_policy.py`. It compares the values in `business_rules` with the active refund policy text. The policy version label is still open.
- **[Proposed]** Current official documents other than the refund policy refer to the rule name, not the numeric value, so each number appears only once.

## 7. Retrieval Interface (Knowledge & Policy Evidence)

- **[Confirmed]** `retrieve(query, as_of, tenant_id="default", k=5, mode="lexical") -> list[Evidence]` is implemented in `knowledge/retrieve.py`. The supported modes are `lexical`, `dense`, and `hybrid`.
- **[Proposed]** Only evidence active on `as_of` is returned (the end date is inclusive), and only evidence belonging to the requested tenant or `default` is included.
- **[Proposed]** Supersession rule: when two versions of the same `doc_id` are both active, the version with the later `effective_from` wins. **[Open]** This rule needs confirmation from Orchestration & Planning.
- **[Proposed]** If no evidence answers the query, the returned list is empty (see gold queries `q19` and `q20`).
- **[Proposed]** The caller passes the same date to Knowledge & Policy Evidence (`as_of`) and to Business Data & Tools' `check_return_policy` (`today`).

## 8. Rejection Reasons and Policy Sections

Business Data & Tools' tools currently return free-text reasons.

**[Proposed]** Each result should also carry a short `reason_code`, allowing Knowledge & Policy Evidence to retrieve the policy section that explains the rejection.

Knowledge & Policy Evidence has implemented the mapping in `knowledge/reason_codes.py`, which also maps the current messages to their corresponding codes.

| Current message [Confirmed] | Proposed `reason_code` | Evidence to retrieve |
|---|---|---|
| Order status is not eligible for a refund. | `status_not_eligible` | `refund-policy:2.0:2` |
| Order is outside the return window. | `outside_return_window` | `refund-policy:2.0:3` |
| No returnable items remaining. | `no_returnable_items` | `refund-policy:2.0:2` |
| Product is not returnable. | `product_not_returnable` | `refund-policy:2.0:2` |
| Requested quantity exceeds remaining quantity. | `quantity_exceeds_remaining` | `refund-policy:2.0:4` |
| Refund was not approved. | `not_approved` | `refund-policy:2.0:6` |
| Idempotency key already used for another action. | `idempotency_key_conflict` | `refund-policy:2.0:8` |

Messages such as `"Order not found."` have no corresponding policy section.

## 9. Change Ownership

- **Knowledge & Policy Evidence:** May independently change `knowledge/` and `tests/m3/`.
- **Business Data & Tools:** May independently change `domain/`, including `domain/tests/`.
- **Joint agreement required:** Changes to this contract, the field names of `Evidence` and `FactRecord`, identifier formats, status names, policy version labels, and reason codes.
- **Orchestration & Planning** owns `orchestration/`.
- **Routing** owns `routing/`.

Neither Knowledge & Policy Evidence nor Business Data & Tools should independently modify the orchestration or routing implementation.

## 10. First Integrated Test

**[Confirmed]** The integration test is written in `tests/m3/test_integration.py`. Its scenarios are calculated from `domain/seed.py`, using `today = 2026-11-30`.

| Order | What the business data seed says | Expected result from `check_return_policy` | Expected evidence from `retrieve` |
|---|---|---|---|
| ORD-1001 | Delivered 2026-11-20 (day 10) | Eligible | `refund-policy:2.0:3` |
| ORD-1005 | Delivered 2026-11-16 (day 14) | Eligible | `refund-policy:2.0:3` |
| ORD-1006 | Delivered 2026-11-15 (day 15) | `outside_return_window` | `refund-policy:2.0:3` |
| ORD-1002 | Delivered 2026-10-01 (day 60) | `outside_return_window` | `refund-policy:2.0:3` |
| ORD-1003 | Status: refunded | `status_not_eligible` | `refund-policy:2.0:2` |
| ORD-1004 | Status: processing, not delivered | `status_not_eligible` | `refund-policy:2.0:2` |
| ORD-1007 | Contains only a non-returnable product | `no_returnable_items` | `refund-policy:2.0:2` |

## 11. Open Items

| # | Item | Responsible Role |
|---|---|---|
| 1 | Policy version label (`v1` or `2.0`) | Business Data & Tools |
| 2 | Order status names (`processing` or `pending`/`shipped`) and seed orders for the missing statuses | Business Data & Tools |
| 3 | Meaning of tenant (`default` or `T1`/`T2`) | Business Data & Tools |
| 4 | Meaning of `evidence_ids` and the optional argument for evidence IDs | Business Data & Tools and Orchestration & Planning |
| 5 | Adding a `reason_code` to tool results | Business Data & Tools |
| 6 | `invoices` and `ledger_entries` tables for "ledger and invoice reconcile" (Workflow A in the project plan) | Business Data & Tools |
| 7 | Logging of rejections: refund policy Section 7 says every rejected request is logged, but only a non-approved commit writes an `operations` row today | Business Data & Tools (change the code) or Knowledge & Policy Evidence (narrow the policy text) |
| 8 | Supersession rule for two active versions | Orchestration & Planning |
| 9 | Ownership check and tenant check are not yet implemented in the tools | Business Data & Tools and Outcome Handling |
