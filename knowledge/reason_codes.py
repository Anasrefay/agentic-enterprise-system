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
    "refund_details_changed": ("approval-policy", "4"),
}

MESSAGE_TO_CODE: dict[str, str] = {
    "Order status is not eligible for a refund.": "status_not_eligible",
    "Order is outside the return window.": "outside_return_window",
    "No returnable items remaining.": "no_returnable_items",
    "Product is not returnable.": "product_not_returnable",
    "Requested quantity exceeds remaining quantity.": "quantity_exceeds_remaining",
    "Refund was not approved.": "not_approved",
    "Idempotency key already used for another action.": "idempotency_key_conflict",
    "Order changed after refund preparation.": "order_changed_after_preparation",
    "Refund details changed after preparation.": "refund_details_changed",
}

NO_POLICY_MESSAGES = frozenset({
    "Order is eligible for a refund.",
    "Order not found.",
    "Return policy configuration not found.",
    "Return window start configuration not found.",
    "Invalid return window start configuration.",
    "Order date required by the return policy is missing.",
    "No items requested for refund.",
    "Invalid refund quantity.",
    "Duplicate order item.",
    "Order item does not belong to this order.",
    "Refund has not been prepared.",
    "Approval must be a boolean value.",
    "Idempotency key is required.",
})


def reason_code_from_message(message: str) -> str | None:
    return MESSAGE_TO_CODE.get(message.strip())


def evidence_id_for(reason_code: str, version: str | None = None) -> str | None:
    target = REASON_SECTIONS.get(reason_code)
    if target is None:
        return None
    doc_id, section = target
    return f"{doc_id}:{version or POLICY_VERSIONS[doc_id]}:{section}"


def evidence_id_for_message(message: str, version: str | None = None) -> str | None:
    code = reason_code_from_message(message)
    return evidence_id_for(code, version) if code else None
