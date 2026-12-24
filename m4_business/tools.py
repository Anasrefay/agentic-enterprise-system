"""M4 - Business tools: small, typed functions over the sandbox database.

Rules for every tool:
  * Money is computed here with Decimal. An LLM never computes a total.
  * Read tools never change the database.
  * Write tools (commit_refund, create_quote, create_purchase_proposal, create_restock_proposals) are
    never called directly by an agent. They are called only through
    M5 `safety.guarded_write`, which checks approval and handles recovery.
  * Write tools are idempotent: the same idempotency key never creates a
    second effect.
"""

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal , ROUND_CEILING
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from m4_business.database import (
    POLICY_VERSION, SANDBOX_TODAY, BusinessRule, Customer, Inventory, Invoice, LedgerEntry,
    Operation, Order, OrderItem, Product, PurchaseProposal, Quote, Refund, RefundItem, Reservation,
)

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


def action_hash(action: dict) -> str:
    """Stable fingerprint of an exact action (used by approvals and idempotency)."""
    return hashlib.sha256(json.dumps(action, sort_keys=True, default=str).encode()).hexdigest()


def rule(s: Session, name: str) -> str:
    return s.get(BusinessRule, name).value


# ------------------------------------------------------------------ reads
def get_order(s: Session, order_id: str) -> dict | None:
    order = s.get(Order, order_id)
    if order is None:
        return None
    items = s.scalars(select(OrderItem).where(OrderItem.order_id == order_id)).all()
    customer = s.get(Customer, order.customer_id)
    return {
        "order_id": order.order_id, "customer_id": order.customer_id,
        "customer_name": customer.name if customer else None,
        "tenant_id": order.tenant_id, "status": order.status,
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
        "total_amount": order.total_amount, "currency": order.currency, "version": order.version,
        "items": [{"order_item_id": i.order_item_id, "product_id": i.product_id,
                   "quantity": i.quantity, "unit_price": i.unit_price} for i in items],
    }


def _refunded_quantities(s: Session, order_id: str) -> dict[str, int]:
    rows = s.execute(
        select(RefundItem.order_item_id, func.sum(RefundItem.quantity))
        .join(Refund, Refund.refund_id == RefundItem.refund_id)
        .where(Refund.order_id == order_id)
        .group_by(RefundItem.order_item_id)
    ).all()
    return {item_id: int(qty) for item_id, qty in rows}


def _refundable_items(s: Session, order_id: str) -> list[dict]:
    refunded = _refunded_quantities(s, order_id)
    result = []
    for item in s.scalars(select(OrderItem).where(OrderItem.order_id == order_id)).all():
        remaining = item.quantity - refunded.get(item.order_item_id, 0)
        if s.get(Product, item.product_id).returnable and remaining > 0:
            result.append({"order_item_id": item.order_item_id, "quantity": remaining,
                           "unit_price": item.unit_price})
    return result


def check_refund_eligibility(s: Session, order_id: str, today: date = SANDBOX_TODAY) -> dict:
    """Refund policy v2.0 sections 2-3: status, return window, returnable items."""
    order = s.get(Order, order_id)
    if order is None:
        return {"eligible": False, "reason_code": "order_not_found", "reason": "Order not found."}
    if order.status not in ("delivered", "partially_refunded"):
        return {"eligible": False, "reason_code": "status_not_eligible",
                "reason": f"Order status '{order.status}' cannot be refunded."}
    days = int(rule(s, "return_window_days"))
    days_passed = (today - order.delivered_at).days
    if not 0 <= days_passed <= days:
        return {"eligible": False, "reason_code": "outside_return_window",
                "reason": f"Delivered {days_passed} days ago; the return window is {days} days.",
                "days_passed": days_passed}
    if not _refundable_items(s, order_id):
        return {"eligible": False, "reason_code": "no_returnable_items",
                "reason": "No returnable items remain in this order."}
    return {"eligible": True, "reason_code": None, "days_passed": days_passed,
            "reason": f"Delivered {days_passed} days ago, inside the {days}-day window.",
            "policy_version": POLICY_VERSION}


def prepare_refund(s: Session, order_id: str) -> dict:
    """Code-computed refund proposal for all remaining returnable items."""
    check = check_refund_eligibility(s, order_id)
    if not check["eligible"]:
        return {"prepared": False, **check}
    order = s.get(Order, order_id)
    items = _refundable_items(s, order_id)
    for item in items:
        item["amount"] = str(money(Decimal(item["unit_price"]) * item["quantity"]))
    total = sum((Decimal(i["amount"]) for i in items), Decimal("0"))
    return {"prepared": True, "order_id": order_id, "tenant_id": order.tenant_id,
            "items": items, "refund_amount": str(money(total)), "currency": order.currency,
            "order_version": order.version, "policy_version": POLICY_VERSION}


def find_operation(s: Session, idempotency_key: str) -> dict | None:
    """Used by M5 recovery: did a write with this key already happen?"""
    op = s.scalar(select(Operation).where(Operation.idempotency_key == idempotency_key))
    if op is None:
        return None
    return {"operation_id": op.operation_id, "status": op.status, "result_ref": op.result_ref,
            "action_hash": op.action_hash}


def get_customer(s: Session, customer_id: str) -> dict | None:
    c = s.get(Customer, customer_id)
    return None if c is None else {"customer_id": c.customer_id, "tenant_id": c.tenant_id,
                                   "name": c.name}


def get_product(s: Session, product_id: str) -> dict | None:
    p = s.get(Product, product_id)
    return None if p is None else {"product_id": p.product_id, "name": p.name,
                                   "unit_price": p.unit_price, "supplier_cost": p.supplier_cost}


def _inventory(s: Session, tenant_id: str, product_id: str) -> Inventory | None:
    return s.scalar(select(Inventory).where(Inventory.tenant_id == tenant_id,
                                            Inventory.product_id == product_id))


def check_stock(s: Session, tenant_id: str, product_id: str, quantity: int) -> dict:
    inv = _inventory(s, tenant_id, product_id)
    available = 0 if inv is None else inv.on_hand - inv.reserved
    return {"product_id": product_id, "available": available, "requested": quantity,
            "enough": available >= quantity}


def price_quote(s: Session, product_id: str, quantity: int, discount_percent) -> dict:
    """Quote totals computed in code (quote policy section 3)."""
    price = money(s.get(Product, product_id).unit_price)
    discount = Decimal(str(discount_percent or 0))
    subtotal = money(price * quantity)
    total = money(subtotal - subtotal * discount / 100)
    limit = Decimal(rule(s, "max_discount_percent"))
    return {"unit_price": str(price), "subtotal": str(subtotal), "discount_percent": str(discount),
            "total_amount": str(total), "max_discount_percent": str(limit),
            "discount_needs_approval": discount > limit, "valid_discount": 0 <= discount <= 100}


def check_shortage(s: Session, tenant_id: str, product_id: str) -> dict:
    inv = _inventory(s, tenant_id, product_id)
    available = 0 if inv is None else inv.on_hand - inv.reserved
    reorder_point, target = int(rule(s, "reorder_point")), int(rule(s, "reorder_target"))
    shortage = available <= reorder_point
    return {"product_id": product_id, "available": available, "reorder_point": reorder_point,
            "shortage": shortage, "proposed_quantity": target - available if shortage else 0}


def recent_demand(s: Session, tenant_id: str, product_id: str, days: int = 30) -> dict:
    since = date.fromordinal(SANDBOX_TODAY.toordinal() - days)
    qty = s.scalar(
        select(func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.order_id == OrderItem.order_id)
        .where(Order.tenant_id == tenant_id, OrderItem.product_id == product_id,
               Order.ordered_at >= since)
    )
    return {"product_id": product_id, "units_ordered_last_30_days": int(qty)}


def check_spend_limit(s: Session, product_id: str, quantity: int) -> dict:
    total = money(Decimal(s.get(Product, product_id).supplier_cost) * quantity)
    limit = money(rule(s, "purchase_spend_limit"))
    return {"estimated_total": str(total), "spend_limit": str(limit), "within_limit": total <= limit}


# ------------------------------------------------------------------ writes
def _existing(s: Session, key: str, hash_: str) -> dict | None:
    op = find_operation(s, key)
    if op is None:
        return None
    if op["action_hash"] != hash_:
        return {"success": False, "reason_code": "idempotency_key_conflict",
                "reason": "Idempotency key was already used for a different action."}
    return {"success": op["status"] == "committed", "replayed": True, **op}


def _log_operation(s: Session, type_: str, tenant_id: str, key: str, hash_: str, ref: str) -> str:
    op_id = f"OP-{uuid4().hex[:8]}"
    s.add(Operation(operation_id=op_id, type=type_, tenant_id=tenant_id, idempotency_key=key,
                    action_hash=hash_, status="committed", result_ref=ref,
                    created_at=datetime.now(timezone.utc)))
    s.flush()
    return op_id


def commit_refund(s: Session, action: dict, idempotency_key: str) -> dict:
    """Write the refund exactly once. `action` is the prepared refund that was approved."""
    hash_ = action_hash(action)
    if (done := _existing(s, idempotency_key, hash_)) is not None:
        return done
    order = s.get(Order, action["order_id"])
    if order.version != action["order_version"]:
        return {"success": False, "reason_code": "order_changed",
                "reason": "Order changed after the refund was prepared and approved."}
    fresh = prepare_refund(s, action["order_id"])
    if not fresh["prepared"] or fresh["refund_amount"] != action["refund_amount"]:
        return {"success": False, "reason_code": "refund_details_changed",
                "reason": "Refund details changed after approval."}

    refund_id = f"RF-{uuid4().hex[:8]}"
    op_id = _log_operation(s, "refund", order.tenant_id, idempotency_key, hash_, refund_id)
    s.add(Refund(refund_id=refund_id, order_id=order.order_id, operation_id=op_id,
                 amount=action["refund_amount"], currency=action["currency"],
                 policy_version=action["policy_version"]))
    s.flush()
    for item in action["items"]:
        s.add(RefundItem(refund_item_id=f"RFI-{uuid4().hex[:8]}", refund_id=refund_id,
                         order_item_id=item["order_item_id"], quantity=item["quantity"],
                         amount=item["amount"]))
    s.add(LedgerEntry(entry_id=f"LE-{uuid4().hex[:8]}", tenant_id=order.tenant_id,
                      order_id=order.order_id, operation_id=op_id, entry_type="refund",
                      amount=str(-money(action["refund_amount"]))))
    invoice = s.scalar(select(Invoice).where(Invoice.order_id == order.order_id))
    invoice.refunded_amount = str(money(invoice.refunded_amount) + money(action["refund_amount"]))
    s.flush()
    fully = not _refundable_items(s, order.order_id)
    order.status = "refunded" if fully else "partially_refunded"
    invoice.status = order.status
    order.version += 1
    s.flush()
    return {"success": True, "refund_id": refund_id, "operation_id": op_id,
            "refund_amount": action["refund_amount"], "order_status": order.status}


def create_quote(s: Session, action: dict, idempotency_key: str) -> dict:
    """Create a quote and reserve its stock in one transaction."""
    hash_ = action_hash(action)
    if (done := _existing(s, idempotency_key, hash_)) is not None:
        return done
    inv = _inventory(s, action["tenant_id"], action["product_id"])
    if inv is None or inv.on_hand - inv.reserved < action["quantity"]:
        return {"success": False, "reason_code": "insufficient_stock", "reason": "Not enough stock."}
    priced = price_quote(s, action["product_id"], action["quantity"], action["discount_percent"])
    if priced["total_amount"] != action["total_amount"]:
        return {"success": False, "reason_code": "price_changed", "reason": "Price changed."}
    quote_id = f"Q-{uuid4().hex[:8]}"
    _log_operation(s, "quote", action["tenant_id"], idempotency_key, hash_, quote_id)
    s.add(Quote(quote_id=quote_id, tenant_id=action["tenant_id"], customer_id=action["customer_id"],
                product_id=action["product_id"], quantity=action["quantity"],
                unit_price=priced["unit_price"], discount_percent=priced["discount_percent"],
                total_amount=priced["total_amount"], status="active"))
    s.flush()
    s.add(Reservation(reservation_id=f"R-{uuid4().hex[:8]}", quote_id=quote_id,
                      inventory_id=inv.inventory_id, quantity=action["quantity"], status="held"))
    inv.reserved += action["quantity"]
    inv.version += 1
    s.flush()
    return {"success": True, "quote_id": quote_id, "total_amount": priced["total_amount"]}


def create_purchase_proposal(s: Session, action: dict, idempotency_key: str) -> dict:
    """Simulated purchase order for replenishment (created only after approval)."""
    hash_ = action_hash(action)
    if (done := _existing(s, idempotency_key, hash_)) is not None:
        return done
    proposal_id = f"PO-{uuid4().hex[:8]}"
    _log_operation(s, "purchase_proposal", action["tenant_id"], idempotency_key, hash_, proposal_id)
    s.add(PurchaseProposal(proposal_id=proposal_id, tenant_id=action["tenant_id"],
                           product_id=action["product_id"], quantity=action["quantity"],
                           estimated_total=action["estimated_total"], status="approved"))
    s.flush()
    return {"success": True, "proposal_id": proposal_id}


def check_stock_levels(s: Session, tenant_id: str) -> list[dict]:
    rows = s.execute( select(Inventory, Product)
        .join(Product, Product.product_id == Inventory.product_id)
        .where(Inventory.tenant_id == tenant_id)
        .order_by(Inventory.product_id)
    ).all()

    return [
        {
            "tenant_id": tenant_id,
            "product_id": product.product_id,
            "product_name": product.name,
            "on_hand": inventory.on_hand,
            "reserved": inventory.reserved,
            "available": inventory.on_hand - inventory.reserved,
            "supplier_cost": str(money(product.supplier_cost)),
        }
        for inventory, product in rows
    ]


def get_sales_rates(s: Session, tenant_id: str, days: int = 30) -> list[dict]:
    since = date.fromordinal(SANDBOX_TODAY.toordinal() - days)
    rows = s.execute(select(OrderItem.product_id, func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.order_id == OrderItem.order_id)
        .where(
            Order.tenant_id == tenant_id,
            Order.ordered_at >= since,
            Order.status.in_(("delivered", "refunded")),
        )
        .group_by(OrderItem.product_id)
        .order_by(OrderItem.product_id)
    ).all()

    units_by_product = {product_id: int(units) for product_id, units in rows}

    products = s.scalars(select(Inventory.product_id)
        .where(Inventory.tenant_id == tenant_id)
        .order_by(Inventory.product_id)
    ).all()

    return [
        {
            "tenant_id": tenant_id,
            "product_id": product_id,
            "units_sold_last_30_days": units_by_product.get(product_id, 0),
            "daily_rate": str(
                (Decimal(units_by_product.get(product_id, 0)) / Decimal(days))
                .quantize(Decimal("0.000001"))
            ),
        }
        for product_id in products
    ]


def build_restock_plan(s: Session, tenant_id: str) -> dict:
    stock_rows = check_stock_levels(s, tenant_id)
    sales_rows = get_sales_rates(s, tenant_id)

    sales_by_product = {row["product_id"]: row for row in sales_rows}

    reorder_point = int(rule(s, "reorder_point"))
    reorder_target = int(rule(s, "reorder_target"))
    coverage_days = int(rule(s, "coverage_days"))
    spend_limit = money(rule(s, "purchase_spend_limit"))

    candidates = []

    for stock in stock_rows:
        product_id = stock["product_id"]
        available = stock["available"]
        sales = sales_by_product[product_id]
        units_sold = sales["units_sold_last_30_days"]

        daily_rate = Decimal(units_sold) / Decimal(30)
        days_left = (
            Decimal(available) / daily_rate
            if daily_rate > 0 else None
        )

        needs_restock = (
            available <= reorder_point
            or (days_left is not None and days_left < coverage_days)
        )

        if not needs_restock:
            continue

        coverage_demand = int(
            (daily_rate * Decimal(coverage_days)).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        order_qty = max(reorder_target, coverage_demand) - available

        if order_qty <= 0:
            continue

        estimated_total = money(Decimal(stock["supplier_cost"]) * order_qty)

        candidates.append({
            **stock,
            "units_sold_last_30_days": units_sold,
            "daily_rate": str(daily_rate.quantize(Decimal("0.000001"))),
            "days_left": (
                str(days_left.quantize(Decimal("0.01")))
                if days_left is not None else None
            ),
            "coverage_days": coverage_days,
            "quantity": order_qty,
            "estimated_total": str(estimated_total),
        })

    candidates.sort(
        key=lambda line: (
            Decimal(line["days_left"])
            if line["days_left"] is not None else Decimal("Infinity"),
            line["product_id"],
        )
    )

    running_total = Decimal("0.00")
    for line in candidates:
        line_cost = money(line["estimated_total"])
        if running_total + line_cost <= spend_limit:
            line["status"] = "approved"
            running_total = money(running_total + line_cost)
        else:
            line["status"] = "deferred"

    return {
        "tenant_id": tenant_id,
        "coverage_days": coverage_days,
        "reorder_point": reorder_point,
        "reorder_target": reorder_target,
        "spend_limit": str(spend_limit),
        "estimated_total": str(money(running_total)),
        "lines": candidates,
    }


def create_restock_proposals(  s: Session, action: dict, idempotency_key: str) -> dict:
    hash_ = action_hash(action)

    if (done := _existing(s, idempotency_key, hash_)) is not None:
        return done

    tenant_id = action["tenant_id"]
    lines = action["lines"]

    approved_lines = [
        line for line in lines if line["status"] == "approved"
    ]

    if not approved_lines:
        return {
            "success": False,
            "reason_code": "no_approved_lines",
            "reason": "The restock plan has no approved lines.",
        }

    spend_limit = money(rule(s, "purchase_spend_limit"))
    total = Decimal("0.00")

    for line in approved_lines:
        if line["quantity"] <= 0:
            return {
                "success": False,
                "reason_code": "invalid_quantity",
                "reason": "Every approved line must have a positive quantity.",
            }

        product = s.get(Product, line["product_id"])
        if product is None:
            return {
                "success": False,
                "reason_code": "unknown_product",
                "reason": f"Unknown product: {line['product_id']}",
            }

        expected_total = money(
            Decimal(product.supplier_cost) * line["quantity"]
        )
        if expected_total != money(line["estimated_total"]):
            return {
                "success": False,
                "reason_code": "total_mismatch",
                "reason": f"Estimated total does not match {line['product_id']}.",
            }

        total += expected_total

    total = money(total)
    if total > spend_limit:
        return {
            "success": False,
            "reason_code": "spend_limit_exceeded",
            "reason": "Approved lines exceed the purchase spend limit.",
        }

    operation_id = f"OP-{uuid4().hex[:8]}"
    proposal_ids = [f"PO-{uuid4().hex[:8]}" for _ in approved_lines]

    s.add(Operation(
        operation_id=operation_id,
        type="purchase_proposal",
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        action_hash=hash_,
        status="committed",
        result_ref=json.dumps(proposal_ids),
        created_at=datetime.now(timezone.utc),
    ))
    s.flush()

    for proposal_id, line in zip(proposal_ids, approved_lines):
        s.add(PurchaseProposal(
            proposal_id=proposal_id,
            tenant_id=tenant_id,
            product_id=line["product_id"],
            quantity=line["quantity"],
            estimated_total=line["estimated_total"],
            status="approved",
        ))

    s.flush()

    return {
        "success": True,
        "operation_id": operation_id,
        "proposal_ids": proposal_ids,
        "proposal_count": len(proposal_ids),
        "estimated_total": str(total),
    }