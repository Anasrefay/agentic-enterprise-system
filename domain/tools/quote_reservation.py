
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from domain.models import Customer, Product, Quote, QuoteItem


def money(value):
    return Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


def create_quote(
    session,
    customer_id,
    tenant_id,
    items,
    discount_percent=Decimal("0"),
    validity_minutes=30,
    currency="EGP",
    policy_version="2.0"
):
    customer = session.query(Customer).filter_by(
        customer_id=customer_id,
        tenant_id=tenant_id
    ).first()

    if not customer:
        return {
            "success": False,
            "reason": "customer_not_found"
        }

    discount_percent = Decimal(str(discount_percent))

    if discount_percent < 0 or discount_percent > 100:
        return {
            "success": False,
            "reason": "invalid_discount"
        }

    if not isinstance(validity_minutes, int) or validity_minutes <= 0:
        return {
            "success": False,
            "reason": "invalid_validity_minutes"
        }

    if not items:
        return {
            "success": False,
            "reason": "empty_quote"
        }

    quote_items = []
    subtotal = Decimal("0.00")

    for item in items:
        product_id = item.get("product_id")
        quantity = item.get("quantity")

        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            return {
                "success": False,
                "reason": "invalid_quantity",
                "product_id": product_id
            }

        product = session.query(Product).filter_by(
            product_id=product_id
        ).first()

        if not product:
            return {
                "success": False,
                "reason": "product_not_found",
                "product_id": product_id
            }

        unit_price = money(product.unit_price)
        line_total = money(unit_price * quantity)

        subtotal += line_total

        quote_items.append({
            "product_id": product_id,
            "quantity": quantity,
            "unit_price": unit_price,
            "line_total": line_total
        })

    subtotal = money(subtotal)

    discount_amount = money(
        subtotal * discount_percent / Decimal("100")
    )

    total_amount = money(subtotal - discount_amount)

    now = datetime.utcnow()
    expires_at = now + timedelta(minutes=validity_minutes)

    quote = Quote(
        quote_id=f"Q-{uuid4().hex}",
        customer_id=customer_id,
        tenant_id=tenant_id,
        status="active",
        subtotal=str(subtotal),
        discount_percent=str(discount_percent),
        discount_amount=str(discount_amount),
        total_amount=str(total_amount),
        currency=currency,
        policy_version=policy_version,
        created_at=now,
        expires_at=expires_at,
        version=1
    )

    session.add(quote)
    session.flush()

    for item in quote_items:
        quote_item = QuoteItem(
            quote_item_id=f"QI-{uuid4().hex}",
            quote_id=quote.quote_id,
            product_id=item["product_id"],
            quantity=item["quantity"],
            unit_price=str(item["unit_price"]),
            line_total=str(item["line_total"])
        )

        session.add(quote_item)

    session.commit()

    return {
        "success": True,
        "quote_id": quote.quote_id,
        "customer_id": customer_id,
        "tenant_id": tenant_id,
        "subtotal": str(subtotal),
        "discount_percent": str(discount_percent),
        "discount_amount": str(discount_amount),
        "total_amount": str(total_amount),
        "currency": currency,
        "status": quote.status,
        "created_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "policy_version": policy_version
    }


def get_quote(session, quote_id, tenant_id):
    quote = session.query(Quote).filter_by(
        quote_id=quote_id,
        tenant_id=tenant_id
    ).first()

    if not quote:
        return {
            "success": False,
            "reason": "quote_not_found"
        }

    items = session.query(QuoteItem).filter_by(
        quote_id=quote_id
    ).all()

    return {
        "success": True,
        "quote_id": quote.quote_id,
        "customer_id": quote.customer_id,
        "tenant_id": quote.tenant_id,
        "status": quote.status,
        "subtotal": str(quote.subtotal),
        "discount_percent": str(quote.discount_percent),
        "discount_amount": str(quote.discount_amount),
        "total_amount": str(quote.total_amount),
        "currency": quote.currency,
        "created_at": quote.created_at.isoformat(),
        "expires_at": quote.expires_at.isoformat(),
        "policy_version": quote.policy_version,
        "items": [
            {
                "product_id": item.product_id,
                "quantity": item.quantity,
                "unit_price": str(item.unit_price),
                "line_total": str(item.line_total)
            }
            for item in items
        ]
    }


def check_quote_validity(session, quote_id, tenant_id):
    quote = session.query(Quote).filter_by(
        quote_id=quote_id,
        tenant_id=tenant_id
    ).first()

    if not quote:
        return {
            "success": False,
            "reason": "quote_not_found"
        }

    if quote.status != "active":
        return {
            "success": False,
            "reason": "quote_not_active",
            "status": quote.status
        }

    if datetime.utcnow() > quote.expires_at:
        quote.status = "expired"
        quote.version += 1
        session.commit()

        return {
            "success": False,
            "reason": "quote_expired",
            "status": "expired"
        }

    return {
        "success": True,
        "quote_id": quote.quote_id,
        "status": "active",
        "expires_at": quote.expires_at.isoformat(),
        "total_amount": str(quote.total_amount),
        "currency": quote.currency
    }
