from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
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
            "returnable": bool(product.returnable)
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
        "items": order_items
    }


def _get_policy_rules(session: Session, today: date) -> dict:
    rules = session.scalars(
        select(BusinessRule).where(
            BusinessRule.effective_from <= today,
            or_(
                BusinessRule.effective_to.is_(None),
                BusinessRule.effective_to >= today
            )
        )
    ).all()

    if not rules:
        return {}

    latest = {}
    for rule in rules:
        if (
            rule.rule_name not in latest
            or rule.effective_from > latest[rule.rule_name].effective_from
        ):
            latest[rule.rule_name] = rule

    versions = {
        rule.policy_version for rule in latest.values()
    }

    if len(versions) != 1:
        return {}

    return latest


def _get_refunded_quantities(session: Session, order_id: str) -> dict:
    rows = session.execute(
        select(
            RefundItem.order_item_id,
            RefundItem.quantity
        )
        .join(Refund, Refund.refund_id == RefundItem.refund_id)
        .where(
            Refund.order_id == order_id,
            Refund.status == "committed"
        )
    ).all()

    refunded = {}

    for item_id, quantity in rows:
        refunded[item_id] = refunded.get(item_id, 0) + quantity

    return refunded


def check_return_policy(session: Session, order_id: str,today: date = SANDBOX_TODAY) -> dict:
    order = session.get(Order, order_id)
    if order is None:
        return {
            "eligible": False,
            "reason": "Order not found."
        }
    rules = _get_policy_rules(session, today)

    if "return_window_days" not in rules:
        return {
            "eligible": False,
            "reason": "Return policy configuration not found."
        }

    days = int(rules["return_window_days"].value)
    policy_version = rules["return_window_days"].policy_version

    if (
        "return_window_start" not in rules
        or rules["return_window_start"].policy_version != policy_version
    ):
        return {
            "eligible": False,
            "reason": "Return window start configuration not found."
        }

    if order.status not in ("delivered", "partially_refunded"):
        return {
            "eligible": False,
            "reason": "Order status is not eligible for a refund.",
            "policy_version": policy_version
        }

    start_field = rules["return_window_start"].value

    if start_field == "delivered_at":
        start_date = order.delivered_at
    elif start_field == "ordered_at":
        start_date = order.ordered_at
    else:
        return {
            "eligible": False,
            "reason": "Invalid return window start configuration.",
            "policy_version": policy_version
        }

    if start_date is None:
        return {
            "eligible": False,
            "reason": "Order date required by the return policy is missing.",
            "policy_version": policy_version
        }

    days_passed = (today - start_date).days

    if days_passed < 0 or days_passed > days:
        return {
            "eligible": False,
            "reason": "Order is outside the return window.",
            "policy_version": policy_version
        }

    refunded = _get_refunded_quantities(session, order_id)

    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    has_returnable_items = False

    for item in items:
        product = session.get(Product, item.product_id)

        if (
            product
            and product.returnable
            and item.quantity - refunded.get(item.order_item_id, 0) > 0
        ):
            has_returnable_items = True
            break

    if not has_returnable_items:
        return {
            "eligible": False,
            "reason": "No returnable items remaining.",
            "policy_version": policy_version
        }

    return {
        "eligible": True,
        "reason": "Order is eligible for a refund.",
        "policy_version": policy_version,
        "return_window_days": days,
        "days_passed": days_passed
    }


def calculate_refund( session: Session, order_id: str, requested_items: list[dict] | None = None) -> dict:
    order = session.get(Order, order_id)
    if order is None:
        return {
            "success": False,
            "reason": "Order not found."
        }

    policy = check_return_policy(session, order_id)

    if not policy["eligible"]:
        return {
            "success": False,
            "reason": policy["reason"]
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
                    "quantity": remaining
                })

    if not requested_items:
        return {
            "success": False,
            "reason": "No items requested for refund."
        }

    total = Decimal("0.00")
    calculated_items = []
    seen = set()

    for requested in requested_items:
        item_id = requested["order_item_id"]
        quantity = requested["quantity"]

        if (
            not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or quantity <= 0
        ):
            return {
                "success": False,
                "reason": "Invalid refund quantity."
            }

        if item_id in seen:
            return {
                "success": False,
                "reason": "Duplicate order item."
            }

        seen.add(item_id)

        item = available.get(item_id)

        if item is None:
            return {
                "success": False,
                "reason": "Order item does not belong to this order."
            }

        product = session.get(Product, item.product_id)

        if not product or not product.returnable:
            return {
                "success": False,
                "reason": "Product is not returnable."
            }

        remaining = item.quantity - refunded.get(item_id, 0)

        if quantity > remaining:
            return {
                "success": False,
                "reason": "Requested quantity exceeds remaining quantity."
            }

        item_amount = Decimal(item.unit_price) * quantity
        total += item_amount

        calculated_items.append({
            "order_item_id": item_id,
            "product_id": item.product_id,
            "quantity": quantity,
            "unit_price": item.unit_price,
            "amount": str(item_amount.quantize(Decimal("0.01")))
        })

    return {
        "success": True,
        "order_id": order_id,
        "refund_amount": str(total.quantize(Decimal("0.01"))),
        "currency": order.currency,
        "policy_version": policy["policy_version"],
        "order_version": order.version,
        "items": calculated_items
    }

def prepare_refund(session: Session, order_id: str,  requested_items: list[dict] | None = None) -> dict:
    calculation = calculate_refund( session, order_id, requested_items )
    if not calculation["success"]:
        return {
            "prepared": False,
            "reason": calculation["reason"]
        }

    return {
        "prepared": True,
        "approval_required": True,
        "order_id": calculation["order_id"],
        "refund_amount": calculation["refund_amount"],
        "currency": calculation["currency"],
        "policy_version": calculation["policy_version"],
        "order_version": calculation["order_version"],
        "items": calculation["items"]
    }


def commit_refund(session: Session, prepared_refund: dict, approved: bool, idempotency_key: str) -> dict:

    if not prepared_refund.get("prepared"):
        return {
            "success": False,
            "reason": "Refund has not been prepared."
        }

    if not isinstance(approved, bool):
        return {
            "success": False,
            "reason": "Approval must be a boolean value."
        }

    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        return {
            "success": False,
            "reason": "Idempotency key is required."
        }

    order_id = prepared_refund["order_id"]

    requested_items = [
        {
            "order_item_id": item["order_item_id"],
            "quantity": item["quantity"]
        }
        for item in prepared_refund["items"]
    ]

    action_data = {
        "order_id": order_id,
        "items": sorted(
            requested_items,
            key=lambda item: item["order_item_id"]
        ),
        "policy_version": prepared_refund["policy_version"]
    }

    action_hash = hashlib.sha256(
        json.dumps(action_data, sort_keys=True).encode()).hexdigest()

    existing = session.scalar(
        select(Operation).where(
            Operation.idempotency_key == idempotency_key
        )
    )

    if existing:
        if existing.action_hash != action_hash:
            return {
                "success": False,
                "reason": "Idempotency key already used for another action."
            }

        return {
            "success": existing.status == "committed",
            "operation_id": existing.operation_id,
            "refund_id": existing.result_ref,
            "status": existing.status,
            "reason": existing.reason
        }

    order = session.get(Order, order_id)

    if order is None:
        return {
            "success": False,
            "reason": "Order not found."
        }

    if order.version != prepared_refund["order_version"]:
        return {
            "success": False,
            "reason": "Order changed after refund preparation."
        }

    calculation = calculate_refund(session, order_id, requested_items)

    if not calculation["success"]:
        return {
            "success": False,
            "reason": calculation["reason"]
        }

    if (
        calculation["refund_amount"] != prepared_refund["refund_amount"]
        or calculation["policy_version"] != prepared_refund["policy_version"]
    ):
        return {
            "success": False,
            "reason": "Refund details changed after preparation."
        }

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
        evidence_ids=json.dumps([
            item["order_item_id"]
            for item in requested_items
        ]),
        result_ref=refund_id if approved else None,
        before_version=order.version,
        after_version=order.version + 1 if approved else order.version
    )

    session.add(operation)
    session.flush()

    if not approved:
        return {
            "success": False,
            "operation_id": operation_id,
            "status": "rejected",
            "reason": "Refund was not approved."
        }

    refund = Refund(
        refund_id=refund_id,
        order_id=order_id,
        operation_id=operation_id,
        amount=calculation["refund_amount"],
        currency=calculation["currency"],
        status="committed",
        created_at=now,
        policy_version=calculation["policy_version"]
    )

    session.add(refund)
    session.flush()

    for item in calculation["items"]: session.add(
            RefundItem(
                refund_item_id=str(uuid4()),
                refund_id=refund_id,
                order_item_id=item["order_item_id"],
                quantity=item["quantity"],
                amount=item["amount"]
            )
        )

    session.flush()

    refunded = _get_refunded_quantities(session, order_id)

    all_items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id)
    ).all()

    fully_refunded = all(
        item.quantity <= refunded.get(item.order_item_id, 0)
        for item in all_items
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
        "order_version": order.version
    }
