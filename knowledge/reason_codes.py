REFUND_POLICY_ID = "refund-policy"
POLICY_VERSIONS = {"refund-policy": "2.0", "approval-policy": "1.0"}
DEFAULT_POLICY_VERSION = POLICY_VERSIONS[REFUND_POLICY_ID]

REASON_SECTIONS: dict[str, tuple[str, str]] = {
    "status_not_eligible": ("refund-policy", "2"),
    "outside_return_window": ("refund-policy", "3"),
    "no_returnable_items": ("refund-policy", "2"),
    "product_not_returnable": ("refund-policy", "2"),
    "quantity_exceeds_remaining": ("refund-policy", "4"),
    "not_approved": ("refund-policy", "6"),
    "idempotency_key_conflict": ("refund-policy", "8"),
    "order_changed_after_preparation": ("approval-policy", "4"),
    "order_changed": ("approval-policy", "4"),
    "refund_details_changed": ("approval-policy", "4"),
}

NO_POLICY = frozenset({
    "order_not_found",
    "policy_evidence_missing",
    "policy_configuration_missing",
    "policy_configuration_invalid",
    "delivery_date_missing",
    "no_items_requested",
    "invalid_refund_quantity",
    "duplicate_order_item",
    "order_item_not_in_order",
    "idempotency_key_required",
    "approval_type_invalid",
    "invalid_quantity",
    "duplicate_item",
    "item_not_in_order",
    "not_prepared",
    "missing_idempotency_key",
    "invalid_approval",
    "tenant_mismatch",
})

def evidence_id_for(reason_code: str | None, version: str | None = None) -> str | None:
    if not reason_code:
        return None
    target = REASON_SECTIONS.get(reason_code)
    if target is None:
        return None
    doc_id, section = target
    return f"{doc_id}:{version or POLICY_VERSIONS[doc_id]}:{section}"

# Backward-compatible helpers for older callers. New integrations use reason codes.
MESSAGE_TO_CODE: dict[str, str] = {}
NO_POLICY_MESSAGES = frozenset()

def reason_code_from_message(message: str) -> str | None:
    return MESSAGE_TO_CODE.get(message.strip())

def evidence_id_for_message(message: str, version: str | None = None) -> str | None:
    code = reason_code_from_message(message)
    return evidence_id_for(code, version) if code else None
