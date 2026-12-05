from datetime import date, datetime
from sqlalchemy.orm import Session

from domain.db import reset_db
from domain.models import (
    BusinessRule, Customer, Operation, Order, OrderItem, Product, Refund, RefundItem,
)

CUSTOMERS = [
    # customer_id, tenant_id, name, email
    ("C-1", "T1", "Mona Ali", "mona@example.com"),
    ("C-2", "T1", "Omar Hassan", "omar@example.com"),
    ("C-3", "T2", "Salma Nabil", "salma@example.com"),   
]

PRODUCTS = [
    # product_id, name, category, unit_price, returnable
    ("P-1", "Wireless Mouse", "accessories", "250.00", 1),
    ("P-2", "Mechanical Keyboard", "accessories", "950.00", 1),
    ("P-3", "USB Hub", "accessories", "150.50", 1),
    ("P-4", "Software License", "software", "400.00", 0),  
]

ORDERS = [
    # order_id, customer_id, tenant_id, status, ordered_at, delivered_at, total, version
    ("ORD-1001", "C-1", "T1", "delivered",  date(2026, 11, 15), date(2026, 11, 20), "1450.00", 1),  
    ("ORD-1002", "C-1", "T1", "delivered",  date(2026, 9, 25),  date(2026, 10, 1),  "451.50",  1),  
    ("ORD-1003", "C-2", "T1", "refunded",   date(2026, 11, 5),  date(2026, 11, 10), "250.00",  2),  
    ("ORD-1004", "C-2", "T1", "processing", date(2026, 11, 28), None,               "950.00",  1),  
    ("ORD-1005", "C-1", "T1", "delivered",  date(2026, 11, 10), date(2026, 11, 16), "301.00",  1),  
    ("ORD-1006", "C-2", "T1", "delivered",  date(2026, 11, 9),  date(2026, 11, 15), "250.00",  1),  
    ("ORD-1007", "C-1", "T1", "delivered",  date(2026, 11, 22), date(2026, 11, 25), "400.00",  1),  
    ("ORD-2001", "C-3", "T2", "delivered",  date(2026, 11, 18), date(2026, 11, 22), "250.00",  1),  
]

ITEMS = [
    # order_id, product_id, quantity
    ("ORD-1001", "P-1", 2),
    ("ORD-1001", "P-2", 1),
    ("ORD-1002", "P-3", 3),
    ("ORD-1003", "P-1", 1),
    ("ORD-1004", "P-2", 1),
    ("ORD-1005", "P-3", 2),
    ("ORD-1006", "P-1", 1),
    ("ORD-1007", "P-4", 1),
    ("ORD-2001", "P-1", 1),
]


def seed_db(engine):
    price = {p[0]: p[3] for p in PRODUCTS}

    with Session(engine) as session:
        session.add_all(
            Customer(customer_id=cid, tenant_id=tid, name=name, email=email)
            for cid, tid, name, email in CUSTOMERS
        )
        session.add_all(
            Product(product_id=pid, name=name, category=cat,
                    unit_price=unit_price, returnable=returnable)
            for pid, name, cat, unit_price, returnable in PRODUCTS
        )
        session.add_all([
            BusinessRule(
                rule_name="return_window_days", policy_version="v1", value="14",
                unit="days", effective_from=date(2026, 1, 1), effective_to=None,
            ),
            BusinessRule(  
                rule_name="return_window_start", policy_version="v1", value="delivered_at",
                unit=None, effective_from=date(2026, 1, 1), effective_to=None,
            ),
        ])
        session.flush()

        session.add_all(
            Order(order_id=oid, customer_id=cid, tenant_id=tid, status=status,
                  ordered_at=ordered, delivered_at=delivered,
                  total_amount=total, currency="EGP", version=version)
            for oid, cid, tid, status, ordered, delivered, total, version in ORDERS
        )
        session.flush()

        session.add_all(
            OrderItem(order_item_id=f"OI-{n}", order_id=oid, product_id=pid,
                      quantity=qty, unit_price=price[pid])
            for n, (oid, pid, qty) in enumerate(ITEMS, start=1)
        )
        session.add(Operation(
            operation_id="OP-SEED-1", type="refund", order_id="ORD-1003",
            tenant_id="T1", idempotency_key="seed-refund-ORD-1003",
            action_hash="seed", status="committed",
            requested_at=datetime(2026, 11, 12, 10, 0),
            decided_at=datetime(2026, 11, 12, 10, 5),
            policy_version="v1", result_ref="RF-SEED-1",
            before_version=1, after_version=2,
        ))
        session.flush()

        session.add(Refund(
            refund_id="RF-SEED-1", order_id="ORD-1003", operation_id="OP-SEED-1",
            amount="250.00", currency="EGP", status="committed",
            created_at=datetime(2026, 11, 12, 10, 5), policy_version="v1",
        ))
        session.flush()

        session.add(RefundItem(  # NEW: the items of the seeded refund (ORD-1003 -> OI-4)
            refund_item_id="RFI-SEED-1", refund_id="RF-SEED-1",
            order_item_id="OI-4", quantity=1, amount="250.00",
        ))
        session.commit()

# Back to the exact same starting state, every time.
def reset_and_seed(engine):
    reset_db(engine)
    seed_db(engine)