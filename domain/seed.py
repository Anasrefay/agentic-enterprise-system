
from datetime import date, datetime

from sqlalchemy.orm import Session

from domain.db import reset_db
from domain.models import (
    BusinessRule,
    Customer,
    Inventory,
    Invoice,
    LedgerEntry,
    Operation,
    Order,
    OrderItem,
    Product,
    Refund,
    RefundItem,
)


CUSTOMERS = [
    ("C-1", "T1", "Mona Ali", "mona@example.com"),
    ("C-2", "T1", "Omar Hassan", "omar@example.com"),
    ("C-3", "T2", "Salma Nabil", "salma@example.com"),
]


PRODUCTS = [
    ("P-1", "Wireless Mouse", "accessories", "250.00", 1),
    ("P-2", "Mechanical Keyboard", "accessories", "950.00", 1),
    ("P-3", "USB Hub", "accessories", "150.50", 1),
    ("P-4", "Software License", "software", "400.00", 0),
]


INVENTORY = [
    ("INV-T1-P1", "T1", "P-1", 10, 2),
    ("INV-T1-P2", "T1", "P-2", 5, 1),
    ("INV-T1-P3", "T1", "P-3", 2, 0),
    ("INV-T1-P4", "T1", "P-4", 0, 0),
    ("INV-T2-P1", "T2", "P-1", 3, 1),
    ("INV-T2-P2", "T2", "P-2", 8, 0),
    ("INV-T2-P3", "T2", "P-3", 4, 0),
    ("INV-T2-P4", "T2", "P-4", 2, 0),
]


ORDERS = [
    ("ORD-1001", "C-1", "T1", "delivered", date(2026, 11, 15), date(2026, 11, 20), "1450.00", 1),
    ("ORD-1002", "C-1", "T1", "delivered", date(2026, 9, 25), date(2026, 10, 1), "451.50", 1),
    ("ORD-1003", "C-2", "T1", "refunded", date(2026, 11, 5), date(2026, 11, 10), "250.00", 2),
    ("ORD-1004", "C-2", "T1", "processing", date(2026, 11, 28), None, "950.00", 1),
    ("ORD-1005", "C-1", "T1", "delivered", date(2026, 11, 10), date(2026, 11, 16), "301.00", 1),
    ("ORD-1006", "C-2", "T1", "delivered", date(2026, 11, 9), date(2026, 11, 15), "250.00", 1),
    ("ORD-1007", "C-1", "T1", "delivered", date(2026, 11, 22), date(2026, 11, 25), "400.00", 1),
    ("ORD-2001", "C-3", "T2", "delivered", date(2026, 11, 18), date(2026, 11, 22), "250.00", 1),
]


ITEMS = [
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


POLICY_VERSION = "2.0"


def seed_db(engine):
    price = {product[0]: product[3] for product in PRODUCTS}

    with Session(engine) as session:
        session.add_all(
            Customer(
                customer_id=customer_id,
                tenant_id=tenant_id,
                name=name,
                email=email,
            )
            for customer_id, tenant_id, name, email in CUSTOMERS
        )

        session.add_all(
            Product(
                product_id=product_id,
                name=name,
                category=category,
                unit_price=unit_price,
                returnable=returnable,
            )
            for product_id, name, category, unit_price, returnable in PRODUCTS
        )

        session.add_all([
            BusinessRule(
                rule_name="return_window_days",
                policy_version=POLICY_VERSION,
                value="14",
                unit="days",
                effective_from=date(2026, 1, 1),
                effective_to=None,
            ),
            BusinessRule(
                rule_name="return_window_start",
                policy_version=POLICY_VERSION,
                value="delivered_at",
                unit=None,
                effective_from=date(2026, 1, 1),
                effective_to=None,
            ),
        ])

        session.flush()

        session.add_all(
            Inventory(
                inventory_id=inventory_id,
                tenant_id=tenant_id,
                product_id=product_id,
                quantity_on_hand=quantity_on_hand,
                quantity_reserved=quantity_reserved,
            )
            for inventory_id, tenant_id, product_id,
            quantity_on_hand, quantity_reserved in INVENTORY
        )

        session.flush()

        session.add_all(
            Order(
                order_id=order_id,
                customer_id=customer_id,
                tenant_id=tenant_id,
                status=status,
                ordered_at=ordered_at,
                delivered_at=delivered_at,
                total_amount=total_amount,
                currency="EGP",
                version=version,
            )
            for (
                order_id,
                customer_id,
                tenant_id,
                status,
                ordered_at,
                delivered_at,
                total_amount,
                version,
            ) in ORDERS
        )

        session.flush()

        session.add_all(
            OrderItem(
                order_item_id=f"OI-{number}",
                order_id=order_id,
                product_id=product_id,
                quantity=quantity,
                unit_price=price[product_id],
            )
            for number, (order_id, product_id, quantity)
            in enumerate(ITEMS, start=1)
        )

        session.flush()

        session.add_all(
            Invoice(
                invoice_id=f"INV-{order_id}",
                order_id=order_id,
                customer_id=customer_id,
                tenant_id=tenant_id,
                subtotal=total_amount,
                discount_amount="0.00",
                total_amount=total_amount,
                currency="EGP",
                status="refunded" if order_id == "ORD-1003" else "paid",
                policy_version=POLICY_VERSION,
                created_at=datetime.combine(ordered_at, datetime.min.time()),
            )
            for (
                order_id,
                customer_id,
                tenant_id,
                status,
                ordered_at,
                delivered_at,
                total_amount,
                version,
            ) in ORDERS
        )

        session.add(
            Operation(
                operation_id="OP-SEED-1",
                type="refund",
                order_id="ORD-1003",
                tenant_id="T1",
                idempotency_key="seed-refund-ORD-1003",
                action_hash="seed",
                status="committed",
                reason=None,
                requested_at=datetime(2026, 11, 12, 10, 0),
                decided_at=datetime(2026, 11, 12, 10, 5),
                policy_version=POLICY_VERSION,
                evidence_ids=None,
                result_ref="RF-SEED-1",
                before_version=1,
                after_version=2,
            )
        )

        session.flush()

        session.add(
            Refund(
                refund_id="RF-SEED-1",
                order_id="ORD-1003",
                operation_id="OP-SEED-1",
                amount="250.00",
                currency="EGP",
                status="committed",
                created_at=datetime(2026, 11, 12, 10, 5),
                policy_version=POLICY_VERSION,
            )
        )

        session.flush()

        session.add(
            RefundItem(
                refund_item_id="RFI-SEED-1",
                refund_id="RF-SEED-1",
                order_item_id="OI-4",
                quantity=1,
                amount="250.00",
            )
        )

        session.add(
            LedgerEntry(
                ledger_entry_id="LEDGER-SEED-1",
                tenant_id="T1",
                order_id="ORD-1003",
                invoice_id="INV-ORD-1003",
                operation_id="OP-SEED-1",
                entry_type="refund",
                amount="-250.00",
                currency="EGP",
                created_at=datetime(2026, 11, 12, 10, 5),
            )
        )

        session.commit()


def reset_and_seed(engine):
    reset_db(engine)
    seed_db(engine)
