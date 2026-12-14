
import pytest
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from domain.db import SANDBOX_TODAY, make_engine
from domain.models import (
    BusinessRule,
    Customer,
    Operation,
    Order,
    OrderItem,
    Product,
    Refund,
)
from domain.seed import reset_and_seed
from domain.tools.refund import POLICY_VERSION


@pytest.fixture
def engine():
    e = make_engine()
    reset_and_seed(e)
    yield e
    e.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


def _count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_row_counts(session):
    assert _count(session, Customer) == 3
    assert _count(session, Product) == 4
    assert _count(session, Order) == 8
    assert _count(session, OrderItem) == 9
    assert _count(session, BusinessRule) == 2
    assert _count(session, Operation) == 1
    assert _count(session, Refund) == 1


def test_every_order_total_equals_sum_of_its_items(session):
    for order in session.scalars(select(Order)):
        items = session.scalars(
            select(OrderItem).where(OrderItem.order_id == order.order_id)
        ).all()

        total = sum(
            Decimal(i.unit_price) * i.quantity for i in items
        )

        assert total == Decimal(order.total_amount), order.order_id


def test_edge_case_delivery_days(session):
    expected_days = {
        "ORD-1001": 10,
        "ORD-1005": 14,
        "ORD-1006": 15,
        "ORD-1002": 60,
        "ORD-1007": 5,
        "ORD-2001": 8,
    }

    for order_id, days in expected_days.items():
        order = session.get(Order, order_id)
        assert (SANDBOX_TODAY - order.delivered_at).days == days, order_id


def test_undelivered_order_has_no_delivery_date(session):
    order = session.get(Order, "ORD-1004")

    assert order.status == "processing"
    assert order.delivered_at is None


def test_refunded_order_has_matching_refund_and_operation(session):
    order = session.get(Order, "ORD-1003")

    refund = session.scalars(
        select(Refund).where(Refund.order_id == "ORD-1003")
    ).one()

    operation = session.get(Operation, refund.operation_id)

    assert order.status == "refunded"
    assert operation.status == "committed"
    assert Decimal(refund.amount) == Decimal(order.total_amount)


def test_return_window_rule(session):
    days_rule = session.get(
        BusinessRule, ("return_window_days", POLICY_VERSION)
    )

    start_rule = session.get(
        BusinessRule, ("return_window_start", POLICY_VERSION)
    )

    assert days_rule.value == "14"
    assert days_rule.effective_to is None

    assert start_rule.value == "delivered_at"
    assert start_rule.effective_to is None


def test_non_returnable_product_and_other_tenant(session):
    assert session.get(Product, "P-4").returnable == 0
    assert session.get(Order, "ORD-2001").tenant_id == "T2"


def test_reset_and_seed_twice_gives_identical_data(engine):
    def snapshot():
        with Session(engine) as s:
            rows = s.execute(
                select(
                    Order.order_id,
                    Order.status,
                    Order.delivered_at,
                    Order.total_amount,
                    Order.version,
                ).order_by(Order.order_id)
            )

            return [tuple(row) for row in rows]

    before = snapshot()

    with Session(engine) as s:
        s.query(Order).update({"status": "refunded"})
        s.commit()

    assert snapshot() != before

    reset_and_seed(engine)

    assert snapshot() == before
