DEFAULT_POLICY_VERSION = "2.0"
REFUND_POLICY_ID = "refund-policy"

REASON_SECTIONS: dict[str, str] = {
    "status_not_eligible": "2",
    "outside_return_window": "3",
    "no_returnable_items": "2",
    "product_not_returnable": "2",
    "quantity_exceeds_remaining": "4",
    "not_approved": "6",
    "idempotency_key_conflict": "8",
}

MESSAGE_TO_CODE: dict[str, str] = {
    "Order status is not eligible for a refund.": "status_not_eligible",
    "Order is outside the return window.": "outside_return_window",
    "No returnable items remaining.": "no_returnable_items",
    "Product is not returnable.": "product_not_returnable",
    "Requested quantity exceeds remaining quantity.": "quantity_exceeds_remaining",
    "Refund was not approved.": "not_approved",
    "Idempotency key already used for another action.": "idempotency_key_conflict",
}


def reason_code_from_message(message: str) -> str | None:
    return MESSAGE_TO_CODE.get(message.strip())


def evidence_id_for(reason_code: str, version: str = DEFAULT_POLICY_VERSION) -> str | None:
    section = REASON_SECTIONS.get(reason_code)
    if section is None:
        return None
    return f"{REFUND_POLICY_ID}:{version}:{section}"


def evidence_id_for_message(message: str, version: str = DEFAULT_POLICY_VERSION) -> str | None:
    code = reason_code_from_message(message)
    return evidence_id_for(code, version) if code else None