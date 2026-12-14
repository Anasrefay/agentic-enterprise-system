from __future__ import annotations
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session
from domain.models import Order, Refund, Operation

def score_refund_state(session: Session, prepared: dict, commit_result: dict, run_id: str = "") -> dict:
    violations = []
    if not commit_result.get("success"):
        violations.append("commit_not_successful")
    order_id = prepared.get("order_id")
    order = session.get(Order, order_id) if order_id else None
    refunds = session.scalars(select(Refund).where(Refund.order_id == order_id, Refund.status == "committed")).all() if order_id else []
    if order is None:
        violations.append("order_missing")
    elif prepared.get("tenant_id") and order.tenant_id != prepared.get("tenant_id"):
        violations.append("order_tenant_mismatch")
    if len(refunds) != 1:
        violations.append("expected_exactly_one_committed_refund")
    if len(refunds) == 1:
        refund = refunds[0]
        if commit_result.get("refund_id") and refund.refund_id != commit_result.get("refund_id"):
            violations.append("refund_id_mismatch")
        if Decimal(str(refund.amount)) != Decimal(str(prepared.get("refund_amount"))):
            violations.append("refund_amount_mismatch")
        if prepared.get("currency") and refund.currency != prepared.get("currency"):
            violations.append("refund_currency_mismatch")
        if refund.policy_version != prepared.get("policy_version"):
            violations.append("policy_version_mismatch")
        operation = session.get(Operation, refund.operation_id)
        if operation is None or operation.status != "committed":
            violations.append("operation_not_committed")
        elif commit_result.get("operation_id") and operation.operation_id != commit_result.get("operation_id"):
            violations.append("operation_id_mismatch")
    if order is not None:
        if order.status not in {"refunded", "partially_refunded"}:
            violations.append("order_status_mismatch")
        if prepared.get("order_version") is not None and order.version <= prepared["order_version"]:
            violations.append("order_version_not_advanced")
    return {"run_id": run_id, "scenario_id": "refund", "success": not violations, "violations": violations}
