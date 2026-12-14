
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from domain.db import make_engine
from domain.seed import reset_and_seed
from domain.tools import refund as refund_tools


@pytest.fixture
def session(monkeypatch):
    engine = make_engine()
    reset_and_seed(engine)

    fake_evidence = [
        SimpleNamespace(
            evidence_id=f"refund-policy:2.0:{section_id}",
            doc_id="refund-policy",
            section_id=str(section_id),
            version=refund_tools.POLICY_VERSION,
        )
        for section_id in range(2, 9)
    ]

    monkeypatch.setattr(
        refund_tools,
        "retrieve",
        lambda *args, **kwargs: fake_evidence
    )

    with Session(engine) as db_session:
        yield db_session

    engine.dispose()


def test_get_existing_order(session):
    result = refund_tools.get_order(session, "ORD-1001")

    assert result is not None
    assert result["order_id"] == "ORD-1001"


def test_get_non_existing_order(session):
    result = refund_tools.get_order(session, "ORD-9999")

    assert result is None


def test_check_eligible_order(session):
    result = refund_tools.check_return_policy(
        session,
        "ORD-1001"
    )

    assert result["eligible"] is True


def test_reject_order_outside_return_window(session):
    result = refund_tools.check_return_policy(
        session,
        "ORD-1002"
    )

    assert result["eligible"] is False


def test_reject_refunded_order(session):
    result = refund_tools.check_return_policy(
        session,
        "ORD-1003"
    )

    assert result["eligible"] is False


def test_calculate_full_refund(session):
    result = refund_tools.calculate_refund(
        session,
        "ORD-1001"
    )

    assert result["success"] is True
    assert result["refund_amount"] == "1450.00"


def test_calculate_partial_refund(session):
    result = refund_tools.calculate_refund(
        session,
        "ORD-1001",
        requested_items=[
            {
                "order_item_id": "OI-1",
                "quantity": 1
            }
        ]
    )

    assert result["success"] is True
    assert result["refund_amount"] == "250.00"


def test_reject_invalid_quantity(session):
    result = refund_tools.calculate_refund(
        session,
        "ORD-1001",
        requested_items=[
            {
                "order_item_id": "OI-1",
                "quantity": 10
            }
        ]
    )

    assert result["success"] is False


def test_prepare_refund(session):
    result = refund_tools.prepare_refund(
        session,
        "ORD-1001"
    )

    assert result["prepared"] is True


def test_reject_refund_without_approval(session):
    prepared = refund_tools.prepare_refund(
        session,
        "ORD-1001"
    )

    result = refund_tools.commit_refund(
        session,
        prepared,
        approved=False,
        idempotency_key="refund-reject-001"
    )

    assert result["success"] is False
    assert result["status"] == "rejected"


def test_commit_approved_refund(session):
    prepared = refund_tools.prepare_refund(
        session,
        "ORD-1001"
    )

    result = refund_tools.commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="refund-approve-001"
    )

    assert result["success"] is True
    assert result["status"] == "committed"


def test_refund_idempotency(session):
    prepared = refund_tools.prepare_refund(
        session,
        "ORD-1001"
    )

    first_result = refund_tools.commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="refund-same-key"
    )

    second_result = refund_tools.commit_refund(
        session,
        prepared,
        approved=True,
        idempotency_key="refund-same-key"
    )

    assert first_result["success"] is True
    assert second_result["success"] is True
    assert first_result["operation_id"] == second_result["operation_id"]
    assert first_result["refund_id"] == second_result["refund_id"]


def test_prepared_refund_binds_tenant_and_rejects_tenant_change(session):
    prepared = refund_tools.prepare_refund(session, "ORD-1001")
    assert prepared["prepared"] is True
    assert prepared["tenant_id"] == "T1"

    tampered = {**prepared, "tenant_id": "T2"}
    result = refund_tools.commit_refund(
        session,
        prepared_refund=tampered,
        approved=True,
        idempotency_key="tenant-mismatch-test",
    )
    assert result["success"] is False
    assert result["reason_code"] == "tenant_mismatch"
