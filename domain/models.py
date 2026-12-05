from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from datetime import date, datetime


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


class Order(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"))
    tenant_id: Mapped[str]
    status: Mapped[str]
    ordered_at: Mapped[date]
    delivered_at: Mapped[date | None]
    total_amount: Mapped[str]
    currency: Mapped[str]
    version: Mapped[int] = mapped_column(server_default="1")


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_item_quantity_positive"),)

    order_item_id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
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
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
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
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))  
    operation_id: Mapped[str] = mapped_column(
        ForeignKey("operations.operation_id"), unique=True
    )
    amount: Mapped[str]
    currency: Mapped[str]
    status: Mapped[str]
    created_at: Mapped[datetime]
    policy_version: Mapped[str]


class RefundItem(Base):
    __tablename__ = "refund_items"

    refund_item_id: Mapped[str] = mapped_column(primary_key=True)
    refund_id: Mapped[str] = mapped_column(ForeignKey("refunds.refund_id"))
    order_item_id: Mapped[str] = mapped_column(ForeignKey("order_items.order_item_id"))
    quantity: Mapped[int]
    amount: Mapped[str]