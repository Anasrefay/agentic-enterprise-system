# Integration Contract: M3 (Knowledge) and M4 (Domain)

Status: implemented Workflow A contract; deferred cross-owner decisions are listed at the end.
Based on Member 4's code on origin/main (commit 06fac56) and Member 3's branch m3-knowledge.

## 1. Purpose and labels
This contract says how policy evidence (M3) and business records (M4) connect without being mixed. Every statement carries a label:
- [Confirmed]: true in the code or files as they exist today.
- [Proposed]: a suggestion from M3, not yet agreed.
- [Deferred — owner confirmation required]: a question that needs an answer before it can become part of the contract.

## 2. Separation rule
- [Confirmed] Policy text and its metadata live in `knowledge/` (M3). Business records live in `domain/` (M4's SQLite database).
- [Proposed] A policy is never stored as a database row, and a business record is never written into a policy document. The two sides meet only through identifiers (section 3).
- [Proposed] If a policy document and a business rule disagree, the business rule in the code is correct and the document is fixed.

## 3. Identifiers
- [Confirmed] A piece of policy evidence has an `evidence_id` (`knowledge/evidence.py`).
- [Proposed] Evidence ID format: `doc_id:version:section_id`, for example `refund-policy:2.0:3`.
- [Proposed] A business record is referenced as `table:id`, for example `orders:ORD-1001` or `order_items:OI-1`.
- [Confirmed] A `FactRecord` (`knowledge/fact.py`) has `source_type` (evidence, record or step) and `source_ref`.
- [Proposed] `source_ref` holds the evidence ID for evidence, the `table:id` text for a record, and the plan node ID for a step.

## 4. Where M3's identifiers live in M4's data
- [Confirmed] `operations` and `refunds` each have a `policy_version` column. `operations` also has `evidence_ids` (text).
- [Confirmed] Today `commit_refund` (`domain/tools/refund.py`) fills `operations.evidence_ids` with the order item IDs of the refund. The `refund_items` table already stores the same information.
- [Proposed] `evidence_ids` holds a JSON list of evidence IDs, for example `["refund-policy:2.0:3"]`. The caller passes this list to `prepare_refund` and `commit_refund` as an optional argument.
- [Deferred — owner confirmation required] M4 agrees to the change, and M1 agrees that the orchestrator passes the list.

## 5. Shared vocabulary
| Topic | Value | Label |
|---|---|---|
| Return window length | 14 days (rule `return_window_days`) | [Confirmed] in M4's seed and in refund policy 2.0, section 3 |
| Return window start | `delivered_at` (rule `return_window_start`). Day 14 is accepted, day 15 is rejected | [Confirmed] in both |
| Rules start date | 2026-01-01 | [Confirmed] in both |
| Order statuses | pending, shipped, delivered, partially_refunded, refunded, cancelled | [Proposed]. M4's seed uses `processing` for one order. [Deferred — owner confirmation required] |
| Policy version labels | M3: current refund policy is "2.0", the expired one is "1.0". M4's rules use "v1" | [Deferred — owner confirmation required]. Proposed: M4 uses the document version, "2.0" |
| Tenant | M3 documents use `default`. M4's seed uses `T1` and `T2`. `business_rules` has no tenant column | [Proposed] `default` means shared by all tenants. [Deferred — owner confirmation required] |
| Dates | ISO format, YYYY-MM-DD | [Confirmed] in M4's tools |
| Money | Decimal strings such as "250.00" | [Confirmed] in M4's models |
| Today's date | M4 uses `SANDBOX_TODAY` (2026-11-30) as the default for its checks | [Confirmed]. [Proposed] the same date is passed to `retrieve` as `as_of` |

## 6. Who owns which values
- [Confirmed] `business_rules` (M4) holds the numbers: `return_window_days` and `return_window_start` today.
- [Confirmed] M3's documents (`knowledge/corpus/`) hold the text.
- [Proposed] A test compares them: for each rule in `business_rules`, the active document states the same value. The tests are in `tests/m3/test_integration.py`. It compares the values in `business_rules` with the active refund policy text. The policy version label is still open.
- [Proposed] Current official documents other than the refund policy refer to the rule name, not the number, so each number appears once.

## 7. Retrieval interface (M3)
- [Confirmed] `retrieve(query, as_of, tenant_id="default", k=5, mode="lexical") -> list[Evidence]` in `knowledge/retrieve.py`. `mode` is `lexical`, `dense` or `hybrid`.
- [Proposed] Only evidence active on `as_of` is returned (the end date is inclusive), and only for the given tenant or `default`.
- [Proposed] Supersession rule: when two versions of the same `doc_id` are both active, the one with the later `effective_from` wins. [Deferred — owner confirmation required] to be confirmed with Member 1.
- [Confirmed] If no eligible section covers enough of the query words, the list is empty (see gold queries q19, q49 and q50). q20 still returns results; see `knowledge/DECISIONS.md`, section 10.
- [Proposed] The caller passes the same date to `retrieve` (`as_of`) and to M4's `check_return_policy` (`today`).

## 8. Rejection reasons and policy sections
M4's tools return free-text reasons today. [Proposed] Each result also carries a short `reason_code`, so that M3 can find the policy section that explains it. M3 has the table as code in `knowledge/reason_codes.py`, which also maps today's messages to a code.

| Current message [Confirmed] | Proposed reason_code | Evidence to retrieve |
|---|---|---|
| Order status is not eligible for a refund. | status_not_eligible | `refund-policy:2.0:2` |
| Order is outside the return window. | outside_return_window | `refund-policy:2.0:3` |
| No returnable items remaining. | no_returnable_items | `refund-policy:2.0:2` |
| Product is not returnable. | product_not_returnable | `refund-policy:2.0:2` |
| Requested quantity exceeds remaining quantity. | quantity_exceeds_remaining | `refund-policy:2.0:4` |
| Refund was not approved. | not_approved | `refund-policy:2.0:6` |
| Idempotency key already used for another action. | idempotency_key_conflict | `refund-policy:2.0:8` |
| Order changed after refund preparation. | order_changed_after_preparation | `approval-policy:1.0:4` |
| Refund details changed after preparation. | refund_details_changed | `approval-policy:1.0:4` |

Messages such as "Order not found." have no policy section.

## 9. What each side may change alone
- M3 alone: `knowledge/` and `tests/m3/`.
- M4 alone: `domain/`, including `domain/tests/`.
- Together: this file, the field names of `Evidence` and `FactRecord`, the ID formats, status names, policy version labels and reason codes.
- Neither of us edits `orchestration/` (M1) or `routing/` (M2).

## 10. First integrated test
[Confirmed] Written in `tests/m3/test_integration.py`. Scenarios computed from `domain/seed.py` with today = 2026-11-30.

| Order | What the seed says | Expected from check_return_policy | Evidence expected from retrieve |
|---|---|---|---|
| ORD-1001 | delivered 2026-11-20 (day 10) | eligible | `refund-policy:2.0:3` |
| ORD-1005 | delivered 2026-11-16 (day 14) | eligible | `refund-policy:2.0:3` |
| ORD-1006 | delivered 2026-11-15 (day 15) | outside_return_window | `refund-policy:2.0:3` |
| ORD-1002 | delivered 2026-10-01 (day 60) | outside_return_window | `refund-policy:2.0:3` |
| ORD-1003 | status refunded | status_not_eligible | `refund-policy:2.0:2` |
| ORD-1004 | status processing, not delivered | status_not_eligible | `refund-policy:2.0:2` |
| ORD-1007 | only a non-returnable product | no_returnable_items | `refund-policy:2.0:2` |

## 11. Deferred owner decisions (outside Workflow A acceptance)
| # | Item | With whom |
|---|---|---|
| 1 | Policy version label ("v1" or "2.0") | M4 |
| 2 | Order status names (`processing` or pending/shipped), and seed orders for the missing statuses | M4 |
| 3 | Meaning of tenant (`default` or T1/T2) | M4 |
| 4 | Meaning of `evidence_ids`, and the optional argument for evidence IDs | M4, M1 |
| 5 | A `reason_code` in tool results | M4 |
| 6 | `invoices` and `ledger_entries` tables for "ledger and invoice reconcile" (plan, Workflow A) | M4 |
| 7 | Logging of rejections: refund policy section 7 says every rejected request is logged, but only a non-approved commit writes an operations row today | M4 (change the code) or M3 (narrow the text) |
| 8 | Supersession rule for two active versions | M1 |
| 9 | Ownership check and tenant check are not in the tools yet | M4, M5 |