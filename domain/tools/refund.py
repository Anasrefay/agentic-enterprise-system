from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4
import hashlib
import json

from sqlalchemy import select, or_
from sqlalchemy.orm import Session

from domain.db import SANDBOX_TODAY
from domain.models import (
    Order,
    OrderItem,
    Product,
    BusinessRule,
    Operation,
    Refund,
    RefundItem,
)
from knowledge.retrieve import retrieve


POLICY_VERSION = "2.0"
POLICY_DOC_ID = "refund-policy"


def _get_refund_evidence(tenant_id: str, today: date) -> list[str]:
    section_queries = {
        "2": "refund eligible orders delivered partially refunded returnable product",
        "3": "refund return window 14 calendar days delivered_at day 14 day 15",
        "4": "refund amount unit price returned quantity already refunded",
        "5": "partial refunds order status refunded partially_refunded",
        "6": "refund approval before commit",
        "7": "rejected refund requests reason policy version operations log",
        "8": "duplicate refund request idempotency key processed twice",
    }

    evidence_by_section = {}

    for section_id, query in section_queries.items():
        results = retrieve(
            query=query,
            as_of=today,
            tenant_id=tenant_id,
            k=10,
            mode="lexical",
        )

        for item in results:
            if (
                item.doc_id == POLICY_DOC_ID
                and item.version == POLICY_VERSION
                and item.section_id == section_id
            ):
                evidence_by_section[section_id] = item.evidence_id
                break

    required_sections = set(section_queries)

    if set(evidence_by_section) != required_sections:
        return []

    return [
        evidence_by_section[section_id]
        for section_id in sorted(evidence_by_section, key=int)
    ]


def get_order(session: Session, order_id: str) -> dict | None:
    order = session.get(Order, order_id)

    if order is None:
        return None

    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    order_items = []

    for item in items:
        product = session.get(Product, item.product_id)

        order_items.append({
            "order_item_id": item.order_item_id,
            "product_id": item.product_id,
            "product_name": product.name,
            "category": product.category,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "returnable": bool(product.returnable),
        })

    return {
        "order_id": order.order_id,
        "customer_id": order.customer_id,
        "tenant_id": order.tenant_id,
        "status": order.status,
        "ordered_at": order.ordered_at.isoformat(),
        "delivered_at": (
            order.delivered_at.isoformat()
            if order.delivered_at else None
        ),
        "total_amount": order.total_amount,
        "currency": order.currency,
        "version": order.version,
        "items": order_items,
    }


def _get_policy_rules(session: Session, today: date) -> dict:
    rules = session.scalars(
        select(BusinessRule).where(
            BusinessRule.policy_version == POLICY_VERSION,
            BusinessRule.effective_from <= today,
            or_(
                BusinessRule.effective_to.is_(None),
                BusinessRule.effective_to >= today,
            ),
        )
    ).all()

    return {rule.rule_name: rule for rule in rules}


def _get_refunded_quantities(session: Session, order_id: str) -> dict:
    rows = session.execute(
        select(
            RefundItem.order_item_id,
            RefundItem.quantity,
        )
        .join(Refund, Refund.refund_id == RefundItem.refund_id)
        .where(
            Refund.order_id == order_id,
            Refund.status == "committed",
        )
    ).all()

    refunded = {}

    for item_id, quantity in rows:
        refunded[item_id] = refunded.get(item_id, 0) + quantity

    return refunded


def _failure(reason_code: str, reason: str, **extra) -> dict:
    return {
        "success": False,
        "reason_code": reason_code,
        "reason": reason,
        **extra,
    }


def check_return_policy(
    session: Session,
    order_id: str,
    today: date = SANDBOX_TODAY,
) -> dict:
    order = session.get(Order, order_id)

    if order is None:
        return {
            "eligible": False,
            "reason_code": "order_not_found",
            "reason": "Order not found.",
        }

    evidence_ids = _get_refund_evidence(order.tenant_id, today)

    if not evidence_ids:
        return {
            "eligible": False,
            "reason_code": "policy_evidence_missing",
            "reason": "Required active refund policy evidence was not found.",
            "policy_version": POLICY_VERSION,
        }

    rules = _get_policy_rules(session, today)

    if "return_window_days" not in rules:
        return {
            "eligible": False,
            "reason_code": "policy_configuration_missing",
            "reason": "Return window configuration was not found.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    if "return_window_start" not in rules:
        return {
            "eligible": False,
            "reason_code": "policy_configuration_missing",
            "reason": "Return window start configuration was not found.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    days = int(rules["return_window_days"].value)
    start_field = rules["return_window_start"].value

    if order.status not in ("delivered", "partially_refunded"):
        return {
            "eligible": False,
            "reason_code": "status_not_eligible",
            "reason": "Order status is not eligible for a refund.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    if start_field == "delivered_at":
        start_date = order.delivered_at
    elif start_field == "ordered_at":
        start_date = order.ordered_at
    else:
        return {
            "eligible": False,
            "reason_code": "policy_configuration_invalid",
            "reason": "Invalid return window start configuration.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    if start_date is None:
        return {
            "eligible": False,
            "reason_code": "delivery_date_missing",
            "reason": "The date required by the return policy is missing.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    if isinstance(start_date, datetime):
        start_date = start_date.date()

    days_passed = (today - start_date).days

    if days_passed < 0 or days_passed > days:
        return {
            "eligible": False,
            "reason_code": "outside_return_window",
            "reason": "Order is outside the return window.",
            "policy_version": POLICY_VERSION,
            "days_passed": days_passed,
            "evidence_ids": evidence_ids,
        }

    refunded = _get_refunded_quantities(session, order_id)

    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    has_returnable_items = False

    for item in items:
        product = session.get(Product, item.product_id)
        remaining = item.quantity - refunded.get(item.order_item_id, 0)

        if product and product.returnable and remaining > 0:
            has_returnable_items = True
            break

    if not has_returnable_items:
        return {
            "eligible": False,
            "reason_code": "no_returnable_items",
            "reason": "No returnable items remain in this order.",
            "policy_version": POLICY_VERSION,
            "evidence_ids": evidence_ids,
        }

    return {
        "eligible": True,
        "reason_code": None,
        "reason": "Order is eligible for a refund.",
        "policy_version": POLICY_VERSION,
        "return_window_days": days,
        "days_passed": days_passed,
        "evidence_ids": evidence_ids,
    }


def calculate_refund(
    session: Session,
    order_id: str,
    requested_items: list[dict] | None = None,
) -> dict:
    order = session.get(Order, order_id)

    if order is None:
        return _failure("order_not_found", "Order not found.")

    policy = check_return_policy(session, order_id)

    if not policy["eligible"]:
        return {
            "success": False,
            "reason_code": policy.get("reason_code"),
            "reason": policy["reason"],
            "policy_version": policy.get("policy_version"),
            "evidence_ids": policy.get("evidence_ids", []),
        }

    order_items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    refunded = _get_refunded_quantities(session, order_id)

    available = {
        item.order_item_id: item
        for item in order_items
    }

    if requested_items is None:
        requested_items = []

        for item in order_items:
            product = session.get(Product, item.product_id)
            remaining = item.quantity - refunded.get(
                item.order_item_id, 0
            )

            if product and product.returnable and remaining > 0:
                requested_items.append({
                    "order_item_id": item.order_item_id,
                    "quantity": remaining,
                })

    if not requested_items:
        return _failure(
            "no_returnable_items",
            "No items were requested for refund.",
            policy_version=policy["policy_version"],
            evidence_ids=policy["evidence_ids"],
        )

    total = Decimal("0.00")
    calculated_items = []
    seen = set()

    for requested in requested_items:
        item_id = requested.get("order_item_id")
        quantity = requested.get("quantity")

        if (
            not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or quantity <= 0
        ):
            return _failure(
                "invalid_quantity",
                "Refund quantity must be a positive integer.",
            )

        if item_id in seen:
            return _failure(
                "duplicate_item",
                "The same order item was requested more than once.",
            )

        seen.add(item_id)

        item = available.get(item_id)

        if item is None:
            return _failure(
                "item_not_in_order",
                "Order item does not belong to this order.",
            )

        product = session.get(Product, item.product_id)

        if not product or not product.returnable:
            return _failure(
                "product_not_returnable",
                "Product is not returnable.",
            )

        remaining = item.quantity - refunded.get(item_id, 0)

        if quantity > remaining:
            return _failure(
                "quantity_exceeds_remaining",
                "Requested quantity exceeds the remaining quantity.",
            )

        item_amount = (
            Decimal(item.unit_price) * quantity
        ).quantize(Decimal("0.01"))

        total += item_amount

        calculated_items.append({
            "order_item_id": item_id,
            "product_id": item.product_id,
            "quantity": quantity,
            "unit_price": item.unit_price,
            "amount": str(item_amount),
        })

    return {
        "success": True,
        "order_id": order_id,
        "tenant_id": order.tenant_id,
        "refund_amount": str(total.quantize(Decimal("0.01"))),
        "currency": order.currency,
        "policy_version": policy["policy_version"],
        "order_version": order.version,
        "evidence_ids": policy["evidence_ids"],
        "items": calculated_items,
    }


def prepare_refund(
    session: Session,
    order_id: str,
    requested_items: list[dict] | None = None,
) -> dict:
    calculation = calculate_refund(
        session,
        order_id,
        requested_items,
    )

    if not calculation["success"]:
        return {
            "prepared": False,
            "reason_code": calculation.get("reason_code"),
            "reason": calculation["reason"],
            "policy_version": calculation.get("policy_version"),
            "evidence_ids": calculation.get("evidence_ids", []),
        }

    return {
        "prepared": True,
        "approval_required": True,
        "order_id": calculation["order_id"],
        "tenant_id": calculation["tenant_id"],
        "refund_amount": calculation["refund_amount"],
        "currency": calculation["currency"],
        "policy_version": calculation["policy_version"],
        "order_version": calculation["order_version"],
        "evidence_ids": calculation["evidence_ids"],
        "items": calculation["items"],
    }


def commit_refund(
    session: Session,
    prepared_refund: dict,
    approved: bool,
    idempotency_key: str,
) -> dict:
    if not prepared_refund.get("prepared"):
        return _failure(
            "not_prepared",
            "Refund has not been prepared.",
        )

    if not isinstance(approved, bool):
        return _failure(
            "invalid_approval",
            "Approval must be a boolean value.",
        )

    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        return _failure(
            "missing_idempotency_key",
            "Idempotency key is required.",
        )

    order_id = prepared_refund["order_id"]

    requested_items = [
        {
            "order_item_id": item["order_item_id"],
            "quantity": item["quantity"],
        }
        for item in prepared_refund["items"]
    ]

    action_data = {
        "tenant_id": prepared_refund.get("tenant_id", ""),
        "order_id": order_id,
        "items": sorted(
            requested_items,
            key=lambda item: item["order_item_id"],
        ),
        "policy_version": prepared_refund["policy_version"],
        "refund_amount": prepared_refund["refund_amount"],
        "currency": prepared_refund["currency"],
        "order_version": prepared_refund["order_version"],
    }

    action_hash = hashlib.sha256(
        json.dumps(action_data, sort_keys=True).encode()
    ).hexdigest()

    existing = session.scalar(
        select(Operation).where(
            Operation.idempotency_key == idempotency_key
        )
    )

    if existing:
        if existing.action_hash != action_hash:
            return _failure(
                "idempotency_key_conflict",
                "Idempotency key was already used for another action.",
            )

        return {
            "success": existing.status == "committed",
            "operation_id": existing.operation_id,
            "refund_id": existing.result_ref,
            "status": existing.status,
            "reason": existing.reason,
        }

    order = session.get(Order, order_id)

    if order is None:
        return _failure("order_not_found", "Order not found.")

    prepared_tenant = prepared_refund.get("tenant_id")
    if prepared_tenant and order.tenant_id != prepared_tenant:
        return _failure("tenant_mismatch", "Prepared refund belongs to another tenant.")

    if order.version != prepared_refund["order_version"]:
        return _failure(
            "order_changed",
            "Order changed after refund preparation.",
        )

    calculation = calculate_refund(
        session,
        order_id,
        requested_items,
    )

    if not calculation["success"]:
        return {
            "success": False,
            "reason_code": calculation.get("reason_code"),
            "reason": calculation["reason"],
        }

    if (
        calculation["refund_amount"] != prepared_refund["refund_amount"]
        or calculation["policy_version"] != prepared_refund["policy_version"]
        or calculation["evidence_ids"] != prepared_refund["evidence_ids"]
    ):
        return _failure(
            "refund_details_changed",
            "Refund details or policy evidence changed after preparation.",
        )

    operation_id = str(uuid4())
    refund_id = str(uuid4())
    now = datetime.now(timezone.utc)

    operation = Operation(
        operation_id=operation_id,
        type="refund",
        order_id=order_id,
        tenant_id=order.tenant_id,
        idempotency_key=idempotency_key,
        action_hash=action_hash,
        status="committed" if approved else "rejected",
        reason=None if approved else "Refund was not approved.",
        requested_at=now,
        decided_at=now,
        policy_version=calculation["policy_version"],
        evidence_ids=json.dumps(calculation["evidence_ids"]),
        result_ref=refund_id if approved else None,
        before_version=order.version,
        after_version=order.version + 1 if approved else order.version,
    )

    session.add(operation)
    session.flush()

    if not approved:
        return {
            "success": False,
            "operation_id": operation_id,
            "status": "rejected",
            "reason_code": "not_approved",
            "reason": "Refund was not approved.",
        }

    refund = Refund(
        refund_id=refund_id,
        order_id=order_id,
        operation_id=operation_id,
        amount=calculation["refund_amount"],
        currency=calculation["currency"],
        status="committed",
        created_at=now,
        policy_version=calculation["policy_version"],
    )

    session.add(refund)
    session.flush()

    for item in calculation["items"]:
        session.add(
            RefundItem(
                refund_item_id=str(uuid4()),
                refund_id=refund_id,
                order_item_id=item["order_item_id"],
                quantity=item["quantity"],
                amount=item["amount"],
            )
        )

    session.flush()

    refunded = _get_refunded_quantities(session, order_id)

    all_items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    returnable_items = [
        item
        for item in all_items
        if session.get(Product, item.product_id).returnable
    ]

    fully_refunded = all(
        item.quantity <= refunded.get(item.order_item_id, 0)
        for item in returnable_items
    )

    order.status = (
        "refunded" if fully_refunded else "partially_refunded"
    )

    order.version += 1

    session.flush()

    return {
        "success": True,
        "operation_id": operation_id,
        "refund_id": refund_id,
        "order_id": order_id,
        "refund_amount": calculation["refund_amount"],
        "currency": calculation["currency"],
        "status": "committed",
        "order_status": order.status,
        "order_version": order.version,
    }
