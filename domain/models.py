
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    name: Mapped[str]
    email: Mapped[str | None]


class Product(Base):
    __tablename__ = "products"

    product_id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    category: Mapped[str | None]
    unit_price: Mapped[str]
    returnable: Mapped[int] = mapped_column(server_default="1")


class Inventory(Base):
    __tablename__ = "inventory"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "product_id",
            name="uq_inventory_tenant_product",
        ),
        CheckConstraint(
            "quantity_on_hand >= 0",
            name="ck_inventory_on_hand",
        ),
        CheckConstraint(
            "quantity_reserved >= 0",
            name="ck_inventory_reserved",
        ),
        CheckConstraint(
            "quantity_reserved <= quantity_on_hand",
            name="ck_inventory_reserved_limit",
        ),
    )

    inventory_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.product_id")
    )
    quantity_on_hand: Mapped[int]
    quantity_reserved: Mapped[int] = mapped_column(server_default="0")
    version: Mapped[int] = mapped_column(server_default="1")


class Reservation(Base):
    __tablename__ = "reservations"

    reservation_id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id")
    )
    tenant_id: Mapped[str]
    status: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    action_hash: Mapped[str]
    version: Mapped[int] = mapped_column(server_default="1")


class ReservationItem(Base):
    __tablename__ = "reservation_items"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_reservation_item_quantity",
        ),
    )

    reservation_item_id: Mapped[str] = mapped_column(primary_key=True)
    reservation_id: Mapped[str] = mapped_column(
        ForeignKey("reservations.reservation_id")
    )
    inventory_id: Mapped[str] = mapped_column(
        ForeignKey("inventory.inventory_id")
    )
    quantity: Mapped[int]


class Order(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id")
    )
    tenant_id: Mapped[str]
    status: Mapped[str]
    ordered_at: Mapped[date]
    delivered_at: Mapped[date | None]
    total_amount: Mapped[str]
    currency: Mapped[str]
    version: Mapped[int] = mapped_column(server_default="1")


class OrderItem(Base):
    __tablename__ = "order_items"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_item_quantity_positive",
        ),
    )

    order_item_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id")
    )
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.product_id")
    )
    quantity: Mapped[int]
    unit_price: Mapped[str]


class BusinessRule(Base):
    __tablename__ = "business_rules"

    rule_name: Mapped[str] = mapped_column(primary_key=True)
    policy_version: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]
    unit: Mapped[str | None]
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]


class Operation(Base):
    __tablename__ = "operations"

    operation_id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id")
    )
    tenant_id: Mapped[str]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    action_hash: Mapped[str]
    status: Mapped[str]
    reason: Mapped[str | None]
    requested_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    policy_version: Mapped[str | None]
    evidence_ids: Mapped[str | None]
    result_ref: Mapped[str | None]
    before_version: Mapped[int | None]
    after_version: Mapped[int | None]


class Refund(Base):
    __tablename__ = "refunds"

    refund_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id")
    )
    operation_id: Mapped[str] = mapped_column(
        ForeignKey("operations.operation_id"),
        unique=True,
    )
    amount: Mapped[str]
    currency: Mapped[str]
    status: Mapped[str]
    created_at: Mapped[datetime]
    policy_version: Mapped[str]


class RefundItem(Base):
    __tablename__ = "refund_items"

    refund_item_id: Mapped[str] = mapped_column(primary_key=True)
    refund_id: Mapped[str] = mapped_column(
        ForeignKey("refunds.refund_id")
    )
    order_item_id: Mapped[str] = mapped_column(
        ForeignKey("order_items.order_item_id")
    )
    quantity: Mapped[int]
    amount: Mapped[str]


class Invoice(Base):
    __tablename__ = "invoices"

    invoice_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id"),
        unique=True,
    )
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id")
    )
    tenant_id: Mapped[str]
    subtotal: Mapped[str]
    discount_amount: Mapped[str]
    total_amount: Mapped[str]
    currency: Mapped[str]
    status: Mapped[str]
    policy_version: Mapped[str]
    created_at: Mapped[datetime]


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    ledger_entry_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id")
    )
    invoice_id: Mapped[str | None] = mapped_column(
        ForeignKey("invoices.invoice_id")
    )
    operation_id: Mapped[str | None] = mapped_column(
        ForeignKey("operations.operation_id")
    )
    entry_type: Mapped[str]
    amount: Mapped[str]
    currency: Mapped[str]
    created_at: Mapped[datetime]


class Quote(Base):
    __tablename__ = "quotes"

    quote_id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id")
    )
    tenant_id: Mapped[str]
    status: Mapped[str]
    subtotal: Mapped[str]
    discount_percent: Mapped[str]
    discount_amount: Mapped[str]
    total_amount: Mapped[str]
    currency: Mapped[str]
    policy_version: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    version: Mapped[int] = mapped_column(server_default="1")


class QuoteItem(Base):
    __tablename__ = "quote_items"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_quote_item_quantity",
        ),
    )

    quote_item_id: Mapped[str] = mapped_column(primary_key=True)
    quote_id: Mapped[str] = mapped_column(
        ForeignKey("quotes.quote_id")
    )
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.product_id")
    )
    quantity: Mapped[int]
    unit_price: Mapped[str]
    line_total: Mapped[str]


class ReplenishmentProposal(Base):
    __tablename__ = "replenishment_proposals"

    proposal_id: Mapped[str] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.product_id")
    )
    current_available: Mapped[int]
    proposed_quantity: Mapped[int]
    estimated_unit_cost: Mapped[str]
    estimated_total: Mapped[str]
    status: Mapped[str]
    created_at: Mapped[datetime]
    policy_version: Mapped[str]
