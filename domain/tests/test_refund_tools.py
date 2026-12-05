
import pytest

from sqlalchemy.orm import Session

from domain.db import make_engine
from domain.seed import reset_and_seed
from domain.tools.refund import (
    get_order,
    check_return_policy,
    calculate_refund,
    prepare_refund,
    commit_refund,
)


@pytest.fixture
def session():
    engine = make_engine()
    reset_and_seed(engine)

    with Session(engine) as db_session:
        yield db_session

    engine.dispose()


# Test 1: get_order

def test_get_existing_order(session):
    result = get_order(session, "ORD-1001")

    assert result is not None
    assert result["order_id"] == "ORD-1001"
    assert len(result["items"]) > 0


def test_get_non_existing_order(session):
    result = get_order(session, "ORD-9999")

    assert result is None


# Test 2: check_return_policy

def test_eligible_order(session):
    result = check_return_policy(session, "ORD-1001")

    assert result["eligible"] is True


def test_order_outside_return_window(session):
    result = check_return_policy(session, "ORD-1002")

    assert result["eligible"] is False


def test_processing_order_not_eligible(session):
    result = check_return_policy(session, "ORD-1004")

    assert result["eligible"] is False


def test_already_refunded_order_not_eligible(session):
    result = check_return_policy(session, "ORD-1003")

    assert result["eligible"] is False


# Test 3: calculate_refund

def test_calculate_full_refund(session):
    result = calculate_refund(session, "ORD-1001")

    assert result["success"] is True
    assert result["refund_amount"] == "1450.00"


def test_calculate_partial_refund(session):
    order = get_order(session, "ORD-1001")
    first_item = order["items"][0]

    result = calculate_refund(
        session,
        "ORD-1001",
        [{
            "order_item_id": first_item["order_item_id"],
            "quantity": 1,
        }],
    )

    assert result["success"] is True
    assert result["refund_amount"] == "250.00"


def test_invalid_refund_quantity(session):
    order = get_order(session, "ORD-1001")
    first_item = order["items"][0]

    result = calculate_refund(
        session,
        "ORD-1001",
        [{
            "order_item_id": first_item["order_item_id"],
            "quantity": 0,
        }],
    )

    assert result["success"] is False


# Test 4: prepare_refund

def test_prepare_refund_success(session):
    result = prepare_refund(session, "ORD-1001")

    assert result["prepared"] is True
    assert result["approval_required"] is True
    assert result["refund_amount"] == "1450.00"


def test_prepare_refund_invalid_order(session):
    result = prepare_refund(session, "ORD-9999")

    assert result["prepared"] is False


# Test 5: commit_refund

def test_commit_refund_approved(session):
    prepared = prepare_refund(session, "ORD-1001")

    result = commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="test-refund-001",
    )

    assert result["success"] is True
    assert result["status"] == "committed"

    session.commit()


def test_commit_refund_rejected(session):
    prepared = prepare_refund(session, "ORD-1001")

    result = commit_refund(
        session,
        prepared,
        approved=False,
        idempotency_key="test-refund-002",
    )

    assert result["success"] is False
    assert result["status"] == "rejected"

    session.commit()


def test_commit_refund_idempotency(session):
    prepared = prepare_refund(session, "ORD-1001")

    first_result = commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="test-refund-003",
    )

    session.commit()

    second_result = commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="test-refund-003",
    )

    assert first_result["operation_id"] == second_result["operation_id"]
    assert first_result["refund_id"] == second_result["refund_id"]
