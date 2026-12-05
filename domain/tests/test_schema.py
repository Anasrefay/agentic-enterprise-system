
from datetime import date, datetime

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from domain.db import make_engine, reset_db
from domain.models import (
    Customer,
    Operation,
    Order,
    OrderItem,
    Product,
    Refund,
)

TABLES = {
    "customers",
    "products",
    "orders",
    "order_items",
    "business_rules",
    "operations",
    "refunds",
    "refund_items",
}


@pytest.fixture
def engine():
    e = make_engine()
    reset_db(e)
    yield e
    e.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


def _base_order(s):
    """One customer, one product, one order with one item."""
    s.add(
        Customer(
            customer_id="C-1",
            tenant_id="T1",
            name="Mona",
            email="m@x.com",
        )
    )

    s.add(
        Product(
            product_id="P-1",
            name="Mouse",
            category="accessories",
            unit_price="100.00",
            returnable=1,
        )
    )

    s.flush()

    s.add(
        Order(
            order_id="O-1",
            customer_id="C-1",
            tenant_id="T1",
            status="delivered",
            ordered_at=date(2026, 11, 1),
            delivered_at=date(2026, 11, 10),
            total_amount="200.00",
            currency="EGP",
        )
    )

    s.flush()

    s.add(
        OrderItem(
            order_item_id="OI-1",
            order_id="O-1",
            product_id="P-1",
            quantity=2,
            unit_price="100.00",
        )
    )

    s.flush()


def _operation(s, op_id, key):
    s.add(
        Operation(
            operation_id=op_id,
            type="refund",
            order_id="O-1",
            tenant_id="T1",
            idempotency_key=key,
            action_hash="hash",
            status="pending",
            requested_at=datetime(2026, 11, 30),
        )
    )

    s.flush()


def _refund(s, refund_id, op_id, order_id="O-1"):
    s.add(
        Refund(
            refund_id=refund_id,
            order_id=order_id,
            operation_id=op_id,
            amount="100.00",
            currency="EGP",
            status="committed",
            created_at=datetime(2026, 11, 30),
            policy_version="v1",
        )
    )

    s.flush()


def test_all_tables_exist(engine):
    assert TABLES <= set(inspect(engine).get_table_names())


def test_foreign_keys_are_enforced(session):
    session.add(
        Order(
            order_id="O-9",
            customer_id="NOPE",
            tenant_id="T1",
            status="delivered",
            ordered_at=date(2026, 11, 1),
            total_amount="10.00",
            currency="EGP",
        )
    )

    with pytest.raises(IntegrityError):
        session.flush()


def test_item_quantity_must_be_positive(session):
    _base_order(session)

    session.add(
        OrderItem(
            order_item_id="OI-2",
            order_id="O-1",
            product_id="P-1",
            quantity=0,
            unit_price="100.00",
        )
    )

    with pytest.raises(IntegrityError):
        session.flush()


def test_same_idempotency_key_is_rejected(session):
    _base_order(session)

    _operation(session, "OP-1", "key-1")

    with pytest.raises(IntegrityError):
        _operation(session, "OP-2", "key-1")


def test_multiple_refunds_for_same_order_are_allowed(session):
    _base_order(session)

    _operation(session, "OP-1", "key-1")
    _operation(session, "OP-2", "key-2")

    _refund(session, "RF-1", "OP-1")
    _refund(session, "RF-2", "OP-2")

    assert session.scalar(
        select(func.count()).select_from(Refund)
    ) == 2


def test_one_operation_cannot_create_two_refunds(session):
    _base_order(session)

    session.add(
        Customer(
            customer_id="C-2",
            tenant_id="T1",
            name="Omar",
            email="o@x.com",
        )
    )

    session.flush()

    session.add(
        Order(
            order_id="O-2",
            customer_id="C-2",
            tenant_id="T1",
            status="delivered",
            ordered_at=date(2026, 11, 1),
            total_amount="50.00",
            currency="EGP",
        )
    )

    session.flush()

    _operation(session, "OP-1", "key-1")

    _refund(session, "RF-1", "OP-1")

    with pytest.raises(IntegrityError):
        _refund(session, "RF-2", "OP-1", order_id="O-2")


def test_server_defaults_are_applied(session):
    _base_order(session)

    order = session.get(Order, "O-1")
    session.refresh(order)

    assert order.version == 1


def test_reset_clears_everything(engine, session):
    _base_order(session)

    session.commit()

    reset_db(engine)
    session.expire_all()

    assert session.scalar(
        select(func.count()).select_from(Order)
    ) == 0


def test_dates_come_back_as_real_dates(session):
    _base_order(session)

    session.commit()
    session.expire_all()

    order = session.get(Order, "O-1")

    assert order.delivered_at == date(2026, 11, 10)
    assert (date(2026, 11, 30) - order.delivered_at).days == 20


def test_plain_text_date_is_rejected(session):
    session.add(
        Customer(
            customer_id="C-7",
            tenant_id="T1",
            name="X",
            email=None,
        )
    )

    session.flush()

    session.add(
        Order(
            order_id="O-7",
            customer_id="C-7",
            tenant_id="T1",
            status="delivered",
            ordered_at="2026-11-01",
            total_amount="10.00",
            currency="EGP",
        )
    )

    with pytest.raises(StatementError):
        session.flush()
