from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from domain.models import Order, Operation, Refund


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    passed_predicates: tuple[str, ...] = ()
    violations: tuple[str, ...] = ()


def verify_refund_postconditions(
    session: Session, prepared: dict, commit_result: dict
) -> VerificationResult:
    """Independently verify committed refund state against the prepared action."""
    passed: list[str] = []
    violations: list[str] = []
    if not commit_result.get("success"):
        return VerificationResult(False, (), ("commit_not_successful",))

    order_id = prepared.get("order_id")
    order = session.get(Order, order_id)
    refunds = session.scalars(
        select(Refund).where(Refund.order_id == order_id, Refund.status == "committed")
    ).all()
    if order is None:
        violations.append("order_missing")
    else:
        passed.append("order_exists")
    if len(refunds) != 1:
        violations.append("exactly_one_committed_refund")
    else:
        refund = refunds[0]
        if Decimal(refund.amount) != Decimal(prepared["refund_amount"]):
            violations.append("refund_amount_matches_prepared")
        else:
            passed.append("refund_amount_matches_prepared")
        if refund.policy_version != prepared["policy_version"]:
            violations.append("policy_version_matches")
        else:
            passed.append("policy_version_matches")
        if order is not None and order.status not in {"refunded", "partially_refunded"}:
            violations.append("order_status_consistent")
        elif order is not None:
            passed.append("order_status_consistent")
        operation = session.get(Operation, refund.operation_id)
        if operation is None or operation.status != "committed":
            violations.append("operation_committed")
        else:
            passed.append("operation_committed")
    return VerificationResult(not violations, tuple(passed), tuple(violations))
