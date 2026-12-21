"""M4 - Business sandbox: SQLAlchemy tables + deterministic seed data.

`new_sandbox()` returns a fresh in-memory SQLite database with the same seed
every time, so every run and every test starts from the same business state.
Money is stored as strings and computed with Decimal (never float).
"""

from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

# Fixed "today" so results are reproducible on any day.
SANDBOX_TODAY = date(2026, 11, 30)
POLICY_VERSION = "2.0"


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"
    customer_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    name: Mapped[str]


class Product(Base):
    __tablename__ = "products"
    product_id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    unit_price: Mapped[str]
    supplier_cost: Mapped[str]
    returnable: Mapped[bool] = mapped_column(default=True)


class Inventory(Base):
    __tablename__ = "inventory"
    __table_args__ = (
        CheckConstraint("on_hand >= 0", name="ck_on_hand"),
        CheckConstraint("reserved >= 0 AND reserved <= on_hand", name="ck_reserved"),
    )
    inventory_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
    on_hand: Mapped[int]
    reserved: Mapped[int] = mapped_column(default=0)
    version: Mapped[int] = mapped_column(default=1)


class Order(Base):
    __tablename__ = "orders"
    order_id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"))
    tenant_id: Mapped[str]
    status: Mapped[str]
    ordered_at: Mapped[date]
    delivered_at: Mapped[date | None]
    total_amount: Mapped[str]
    currency: Mapped[str] = mapped_column(default="EGP")
    version: Mapped[int] = mapped_column(default=1)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_item_qty"),)
    order_item_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
    quantity: Mapped[int]
    unit_price: Mapped[str]


class Invoice(Base):
    __tablename__ = "invoices"
    invoice_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"), unique=True)
    tenant_id: Mapped[str]
    total_amount: Mapped[str]
    refunded_amount: Mapped[str] = mapped_column(default="0.00")
    status: Mapped[str] = mapped_column(default="paid")


class BusinessRule(Base):
    __tablename__ = "business_rules"
    rule_name: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]
    policy_version: Mapped[str] = mapped_column(default=POLICY_VERSION)


class Operation(Base):
    """Every protected write is logged here first (idempotency + recovery)."""

    __tablename__ = "operations"
    operation_id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]  # refund | quote | purchase_proposal
    tenant_id: Mapped[str]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    action_hash: Mapped[str]
    status: Mapped[str]  # committed | rejected
    result_ref: Mapped[str | None]
    created_at: Mapped[datetime]


class Refund(Base):
    __tablename__ = "refunds"
    refund_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    operation_id: Mapped[str] = mapped_column(ForeignKey("operations.operation_id"), unique=True)
    amount: Mapped[str]
    currency: Mapped[str]
    policy_version: Mapped[str]


class RefundItem(Base):
    __tablename__ = "refund_items"
    refund_item_id: Mapped[str] = mapped_column(primary_key=True)
    refund_id: Mapped[str] = mapped_column(ForeignKey("refunds.refund_id"))
    order_item_id: Mapped[str] = mapped_column(ForeignKey("order_items.order_item_id"))
    quantity: Mapped[int]
    amount: Mapped[str]


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    entry_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    operation_id: Mapped[str] = mapped_column(ForeignKey("operations.operation_id"))
    entry_type: Mapped[str]
    amount: Mapped[str]


class Quote(Base):
    __tablename__ = "quotes"
    quote_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"))
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
    quantity: Mapped[int]
    unit_price: Mapped[str]
    discount_percent: Mapped[str]
    total_amount: Mapped[str]
    status: Mapped[str]  # active | cancelled


class Reservation(Base):
    __tablename__ = "reservations"
    reservation_id: Mapped[str] = mapped_column(primary_key=True)
    quote_id: Mapped[str] = mapped_column(ForeignKey("quotes.quote_id"))
    inventory_id: Mapped[str] = mapped_column(ForeignKey("inventory.inventory_id"))
    quantity: Mapped[int]
    status: Mapped[str]  # held | released


class PurchaseProposal(Base):
    """Replenishment purchase (simulated, never sent to a real supplier)."""

    __tablename__ = "purchase_proposals"
    proposal_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
    quantity: Mapped[int]
    estimated_total: Mapped[str]
    status: Mapped[str]  # approved


# ---------------------------------------------------------------- seed data
CUSTOMERS = [("C-1", "T1", "Mona Ali"), ("C-2", "T1", "Omar Hassan"), ("C-3", "T2", "Salma Nabil")]

PRODUCTS = [  # id, name, price, supplier cost, returnable
    ("P-1", "Wireless Mouse", "250.00", "150.00", True),
    ("P-2", "Mechanical Keyboard", "950.00", "600.00", True),
    ("P-3", "USB Hub", "150.50", "90.00", True),
    ("P-4", "Software License", "400.00", "300.00", False),
    ("P-5", "Wireless Earbuds", "700.00", "420.00", True),
    ("P-6", "Laptop Stand", "550.00", "330.00", True),
    ("P-7", "Webcam", "850.00", "510.00", True),
    ("P-8", "HDMI Cable", "120.00", "65.00", True),
]

INVENTORY = [  # id, tenant, product, on_hand, reserved
    ("INV-T1-P1", "T1", "P-1", 10, 2), ("INV-T1-P2", "T1", "P-2", 5, 1),
    ("INV-T1-P3", "T1", "P-3", 2, 0), ("INV-T1-P4", "T1", "P-4", 0, 0),
    ("INV-T2-P1", "T2", "P-1", 3, 1), ("INV-T2-P2", "T2", "P-2", 8, 0),
    ("INV-T1-P5", "T1", "P-5", 18, 0), ("INV-T1-P6", "T1", "P-6", 4, 0),
    ("INV-T1-P7", "T1", "P-7", 7, 0), ("INV-T1-P8", "T1", "P-8", 12, 0),
    ("INV-T2-P5", "T2", "P-5", 15, 0), ("INV-T2-P6", "T2", "P-6", 3, 0),
    ("INV-T2-P7", "T2", "P-7", 6, 0), ("INV-T2-P8", "T2", "P-8", 10, 0),
]

ORDERS = [  # id, customer, tenant, status, ordered, delivered, total
    ("ORD-1001", "C-1", "T1", "delivered", date(2026, 11, 15), date(2026, 11, 20), "1450.00"),
    ("ORD-1002", "C-1", "T1", "delivered", date(2026, 9, 25), date(2026, 10, 1), "451.50"),
    ("ORD-1003", "C-2", "T1", "refunded", date(2026, 11, 5), date(2026, 11, 10), "250.00"),
    ("ORD-1004", "C-2", "T1", "processing", date(2026, 11, 28), None, "950.00"),
    ("ORD-1005", "C-1", "T1", "delivered", date(2026, 11, 10), date(2026, 11, 16), "301.00"),
    ("ORD-1007", "C-1", "T1", "delivered", date(2026, 11, 22), date(2026, 11, 25), "400.00"),
    ("ORD-2001", "C-3", "T2", "delivered", date(2026, 11, 18), date(2026, 11, 22), "250.00"),
    ("ORD-3014", "C-3", "T2", "delivered", date(2026, 11, 4), date(2026, 11, 6), "700.00"),
    ("ORD-3015", "C-1", "T1", "delivered", date(2026, 11, 15), date(2026, 11, 17), "1700.00"),
    ("ORD-3016", "C-3", "T2", "delivered", date(2026, 11, 26), date(2026, 11, 28), "700.00"),
    ("ORD-3017", "C-1", "T1", "delivered", date(2026, 9, 8), date(2026, 9, 10), "1400.00"),
    ("ORD-3018", "C-3", "T2", "delivered", date(2026, 9, 19), date(2026, 9, 21), "850.00"),
    ("ORD-3019", "C-1", "T1", "delivered", date(2026, 9, 30), date(2026, 10, 2), "1400.00"),
    ("ORD-3020", "C-3", "T2", "delivered", date(2026, 10, 11), date(2026, 10, 13), "550.00"),
    ("ORD-3021", "C-1", "T1", "delivered", date(2026, 10, 22), date(2026, 10, 24), "1700.00"),
    ("ORD-3022", "C-3", "T2", "delivered", date(2026, 11, 2), date(2026, 11, 4), "700.00"),
    ("ORD-3023", "C-1", "T1", "delivered", date(2026, 11, 13), date(2026, 11, 15), "1400.00"),
    ("ORD-3024", "C-3", "T2", "delivered", date(2026, 11, 24), date(2026, 11, 26), "850.00"),
    ("ORD-3025", "C-1", "T1", "delivered", date(2026, 9, 6), date(2026, 9, 8), "1900.00"),
    ("ORD-3026", "C-3", "T2", "delivered", date(2026, 9, 17), date(2026, 9, 19), "700.00"),
    ("ORD-3027", "C-1", "T1", "delivered", date(2026, 9, 28), date(2026, 9, 30), "1700.00"),
    ("ORD-3028", "C-3", "T2", "delivered", date(2026, 10, 9), date(2026, 10, 11), "700.00"),
    ("ORD-3029", "C-1", "T1", "delivered", date(2026, 10, 20), date(2026, 10, 22), "1400.00"),
    ("ORD-3030", "C-3", "T2", "delivered", date(2026, 10, 31), date(2026, 11, 2), "550.00"),
    ("ORD-3031", "C-1", "T1", "delivered", date(2026, 11, 11), date(2026, 11, 13), "1400.00"),
    ("ORD-3032", "C-3", "T2", "delivered", date(2026, 11, 22), date(2026, 11, 24), "700.00"),
    ("ORD-3033", "C-1", "T1", "delivered", date(2026, 9, 4), date(2026, 9, 6), "1700.00"),
    ("ORD-3034", "C-3", "T2", "delivered", date(2026, 9, 15), date(2026, 9, 17), "700.00"),
    ("ORD-3035", "C-1", "T1", "delivered", date(2026, 9, 26), date(2026, 9, 28), "1900.00"),
    ("ORD-3036", "C-3", "T2", "delivered", date(2026, 10, 7), date(2026, 10, 9), "850.00"),
    ("ORD-3037", "C-1", "T1", "delivered", date(2026, 10, 18), date(2026, 10, 20), "1400.00"),
    ("ORD-3038", "C-3", "T2", "delivered", date(2026, 10, 29), date(2026, 10, 31), "700.00"),
    ("ORD-3039", "C-1", "T1", "delivered", date(2026, 11, 9), date(2026, 11, 11), "1700.00"),
    ("ORD-3040", "C-3", "T2", "delivered", date(2026, 11, 20), date(2026, 11, 22), "550.00"),
    ("ORD-3041", "C-1", "T1", "delivered", date(2026, 9, 2), date(2026, 9, 4), "1400.00"),
    ("ORD-3042", "C-3", "T2", "delivered", date(2026, 9, 13), date(2026, 9, 15), "850.00"),
    ("ORD-3043", "C-1", "T1", "delivered", date(2026, 9, 24), date(2026, 9, 26), "1400.00"),
    ("ORD-3044", "C-3", "T2", "delivered", date(2026, 10, 5), date(2026, 10, 7), "700.00"),
    ("ORD-3045", "C-1", "T1", "delivered", date(2026, 10, 16), date(2026, 10, 18), "1700.00"),
    ("ORD-3046", "C-3", "T2", "delivered", date(2026, 10, 27), date(2026, 10, 29), "700.00"),
    ("ORD-3047", "C-1", "T1", "delivered", date(2026, 11, 7), date(2026, 11, 9), "1400.00"),
    ("ORD-3048", "C-3", "T2", "delivered", date(2026, 11, 18), date(2026, 11, 20), "850.00"),
    ("ORD-3049", "C-1", "T1", "delivered", date(2026, 11, 29), date(2026, 12, 1), "1400.00"),
    ("ORD-3050", "C-3", "T2", "delivered", date(2026, 9, 11), date(2026, 9, 13), "550.00"),
]

ORDER_ITEMS = [  # order, product, quantity
    ("ORD-1001", "P-1", 2), ("ORD-1001", "P-2", 1), ("ORD-1002", "P-3", 3),
    ("ORD-1003", "P-1", 1), ("ORD-1004", "P-2", 1), ("ORD-1005", "P-3", 2),
    ("ORD-1007", "P-4", 1), ("ORD-2001", "P-1", 1),    ("ORD-3016", "P-5", 1),
    ("ORD-3017", "P-5", 2),("ORD-3018", "P-7", 1),  ("ORD-3019", "P-5", 2),
    ("ORD-3020", "P-6", 1),("ORD-3021", "P-7", 2), ("ORD-3022", "P-5", 1),
    ("ORD-3023", "P-5", 2), ("ORD-3024", "P-7", 1), ("ORD-3025", "P-2", 2),
    ("ORD-3026", "P-5", 1),("ORD-3027", "P-7", 2),("ORD-3028", "P-5", 1),
    ("ORD-3029", "P-5", 2),("ORD-3030", "P-6", 1),("ORD-3031", "P-5", 2),
    ("ORD-3032", "P-5", 1),  ("ORD-3033", "P-7", 2), ("ORD-3034", "P-5", 1),
    ("ORD-3035", "P-2", 2),("ORD-3036", "P-7", 1), ("ORD-3037", "P-5", 2),
    ("ORD-3038", "P-5", 1), ("ORD-3039", "P-7", 2), ("ORD-3040", "P-6", 1),
    ("ORD-3041", "P-5", 2),("ORD-3042", "P-7", 1), ("ORD-3043", "P-5", 2),
    ("ORD-3044", "P-5", 1),("ORD-3045", "P-7", 2), ("ORD-3046", "P-5", 1),
    ("ORD-3047", "P-5", 2), ("ORD-3048", "P-7", 1),("ORD-3049", "P-5", 2),
    ("ORD-3050", "P-6", 1),
]

BUSINESS_RULES = {
    "return_window_days": "14",          # refund policy section 3
    "max_discount_percent": "10",        # quote policy section 4 (above -> approval)
    "reorder_point": "3",                # replenishment: reorder when available <= 3
    "reorder_target": "10",              # ... up to 10 available units
    "purchase_spend_limit": "5000.00", 
    "coverage_days": "30",
    "refund_rate_warning": "0.20",
    "repeat_refund_customer": "2",
    "dead_stock_days": "60",  # replenishment policy section 4
}


def new_sandbox() -> Engine:
    """Create a fresh in-memory database filled with the seed data."""
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys = ON")

    Base.metadata.create_all(engine)
    prices = {p[0]: p[2] for p in PRODUCTS}
    with Session(engine) as s:
        s.add_all(Customer(customer_id=c, tenant_id=t, name=n) for c, t, n in CUSTOMERS)
        s.add_all(
            Product(product_id=p, name=n, unit_price=price, supplier_cost=cost, returnable=r)
            for p, n, price, cost, r in PRODUCTS
        )
        s.add_all(BusinessRule(rule_name=k, value=v) for k, v in BUSINESS_RULES.items())
        s.flush()
        s.add_all(
            Inventory(inventory_id=i, tenant_id=t, product_id=p, on_hand=h, reserved=r)
            for i, t, p, h, r in INVENTORY
        )
        for oid, cid, tid, status, ordered, delivered, total in ORDERS:
            s.add(Order(order_id=oid, customer_id=cid, tenant_id=tid, status=status,
                        ordered_at=ordered, delivered_at=delivered, total_amount=total))
        s.flush()
        refund_order_ids = { "ORD-1003",   "ORD-3016",
                             "ORD-3017",   "ORD-3019",
                             "ORD-3022",   "ORD-3023",
                             "ORD-3026",
        }

        for oid, _, tid, _, _, _, total in ORDERS:
            refunded = oid in refund_order_ids
            # ORD-3016 has an intentional invoice/refund mismatch.
            refunded_amount = (
                "650.00" if oid == "ORD-3016"
                else total if refunded
                else "0.00"
            )

            s.add(Invoice(
                invoice_id=f"INV-{oid}",
                order_id=oid,
                tenant_id=tid,
                total_amount=total,
                refunded_amount=refunded_amount,
                status="refunded" if refunded else "paid"
            ))
        s.flush()
        for n, (oid, pid, qty) in enumerate(ORDER_ITEMS, start=1):
            s.add(OrderItem(order_item_id=f"OI-{n}", order_id=oid, product_id=pid,
                            quantity=qty, unit_price=prices[pid]))
        s.flush()
        # ORD-1003 was already fully refunded before the sandbox starts.
        s.add(Operation(operation_id="OP-SEED-1", type="refund", tenant_id="T1",
                        idempotency_key="seed-refund-ORD-1003", action_hash="seed",
                        status="committed", result_ref="RF-SEED-1",
                        created_at=datetime(2026, 11, 12, 10, 0)))
        s.flush()
        s.add(Refund(refund_id="RF-SEED-1", order_id="ORD-1003", operation_id="OP-SEED-1",
                     amount="250.00", currency="EGP", policy_version=POLICY_VERSION))
        s.flush()
        s.add(RefundItem(refund_item_id="RFI-SEED-1", refund_id="RF-SEED-1",
                         order_item_id="OI-4", quantity=1, amount="250.00"))
        s.add(LedgerEntry(entry_id="LE-SEED-1", tenant_id="T1", order_id="ORD-1003",
                          operation_id="OP-SEED-1", entry_type="refund", amount="-250.00"))
        # Six additional refunds concentrated on P-5 (Wireless Earbuds).
        refund_data = [
            ("ORD-3016", "T2", "OI-9", "700.00"),
            ("ORD-3017", "T1", "OI-10", "1400.00"),
            ("ORD-3019", "T1", "OI-12", "1400.00"),
            ("ORD-3022", "T2", "OI-15", "700.00"),
            ("ORD-3023", "T1", "OI-16", "1400.00"),
            ("ORD-3026", "T2", "OI-19", "700.00"),
        ]

        for i, (order_id, tenant_id, order_item_id, amount) in enumerate(refund_data, start=2):
            operation_id = f"OP-SEED-{i}"
            refund_id = f"RF-SEED-{i}"

            s.add(Operation(
                operation_id=operation_id,
                type="refund",
                tenant_id=tenant_id,
                idempotency_key=f"seed-refund-{order_id}",
                action_hash="seed",
                status="committed",
                result_ref=refund_id,
                created_at=datetime(2026, 11, 25, 10, i)
            ))
            s.flush()

            s.add(Refund(
                refund_id=refund_id,
                order_id=order_id,
                operation_id=operation_id,
                amount=amount,
                currency="EGP",
                policy_version=POLICY_VERSION
            ))
            s.flush()

            s.add(RefundItem(
                refund_item_id=f"RFI-SEED-{i}",
                refund_id=refund_id,
                order_item_id=order_item_id,
                quantity=1 if amount in {"700.00"} else 2,
                amount=amount
            ))

            s.add(LedgerEntry(
                entry_id=f"LE-SEED-{i}",
                tenant_id=tenant_id,
                order_id=order_id,
                operation_id=operation_id,
                entry_type="refund",
                amount=f"-{amount}"
            ))
        s.commit()
    return engine
