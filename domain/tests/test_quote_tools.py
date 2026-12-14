
import pytest
from sqlalchemy.orm import Session

from domain.db import make_engine
from domain.seed import reset_and_seed
from domain.tools.quote_reservation import (
    create_quote,
    get_quote,
    check_quote_validity
)


@pytest.fixture
def session():
    engine = make_engine()
    reset_and_seed(engine)

    with Session(engine) as db_session:
        yield db_session

    engine.dispose()


def test_create_quote(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 2},
            {"product_id": "P-2", "quantity": 1}
        ]
    )

    assert result["success"] is True
    assert result["subtotal"] == "1450.00"
    assert result["discount_amount"] == "0.00"
    assert result["total_amount"] == "1450.00"
    assert result["status"] == "active"


def test_create_quote_with_discount(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 2}
        ],
        discount_percent=10
    )

    assert result["success"] is True
    assert result["subtotal"] == "500.00"
    assert result["discount_amount"] == "50.00"
    assert result["total_amount"] == "450.00"


def test_reject_unknown_customer(session):
    result = create_quote(
        session,
        customer_id="C-999",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 1}
        ]
    )

    assert result["success"] is False
    assert result["reason"] == "customer_not_found"


def test_reject_invalid_discount(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 1}
        ],
        discount_percent=110
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_discount"


def test_reject_empty_quote(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[]
    )

    assert result["success"] is False
    assert result["reason"] == "empty_quote"


def test_reject_invalid_quantity(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 0}
        ]
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_quantity"


def test_reject_unknown_product(session):
    result = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-999", "quantity": 1}
        ]
    )

    assert result["success"] is False
    assert result["reason"] == "product_not_found"


def test_get_existing_quote(session):
    created = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 2}
        ]
    )

    result = get_quote(
        session,
        created["quote_id"],
        "T1"
    )

    assert result["success"] is True
    assert result["quote_id"] == created["quote_id"]
    assert len(result["items"]) == 1
    assert result["items"][0]["quantity"] == 2


def test_get_non_existing_quote(session):
    result = get_quote(
        session,
        "Q-999",
        "T1"
    )

    assert result["success"] is False
    assert result["reason"] == "quote_not_found"


def test_check_active_quote(session):
    created = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 1}
        ]
    )

    result = check_quote_validity(
        session,
        created["quote_id"],
        "T1"
    )

    assert result["success"] is True
    assert result["status"] == "active"


def test_expired_quote(session):
    from datetime import datetime, timedelta
    from domain.models import Quote

    created = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 1}
        ]
    )

    quote = session.query(Quote).filter_by(
        quote_id=created["quote_id"]
    ).first()

    quote.expires_at = datetime.utcnow() - timedelta(minutes=1)
    session.commit()

    result = check_quote_validity(
        session,
        created["quote_id"],
        "T1"
    )

    assert result["success"] is False
    assert result["reason"] == "quote_expired"
    assert result["status"] == "expired"


def test_quote_tenant_isolation(session):
    created = create_quote(
        session,
        customer_id="C-1",
        tenant_id="T1",
        items=[
            {"product_id": "P-1", "quantity": 1}
        ]
    )

    result = get_quote(
        session,
        created["quote_id"],
        "T2"
    )

    assert result["success"] is False
    assert result["reason"] == "quote_not_found"
