from datetime import datetime

from sqlalchemy.orm import Session

from domain.db import make_engine
from domain.models import Operation, Order, Refund
from domain.seed import reset_and_seed
from evaluation.oracle import score_refund_state


def test_independent_oracle_checks_persisted_refund_state():
    engine = make_engine()
    reset_and_seed(engine)
    prepared = {
        "order_id": "ORD-1005",
        "refund_amount": "301.00",
        "policy_version": "2.0",
        "tenant_id": "T1",
        "currency": "EGP",
        "order_version": 1,
    }
    commit = {
        "success": True,
        "operation_id": "OP-ORACLE-1",
        "refund_id": "RF-ORACLE-1",
    }
    with Session(engine) as session, session.begin():
        session.add(Operation(
            operation_id="OP-ORACLE-1", type="refund", order_id="ORD-1005",
            tenant_id="T1", idempotency_key="oracle:ORD-1005",
            action_hash="a" * 64, status="committed", reason=None,
            requested_at=datetime(2026, 11, 30), decided_at=datetime(2026, 11, 30),
            policy_version="2.0", evidence_ids="[]", result_ref="RF-ORACLE-1",
            before_version=1, after_version=2,
        ))
        session.flush()
        order = session.get(Order, "ORD-1005")
        order.status = "refunded"
        order.version = 2
        session.add(Refund(
            refund_id="RF-ORACLE-1", order_id="ORD-1005",
            operation_id="OP-ORACLE-1", amount="301.00", currency="EGP",
            status="committed", created_at=datetime(2026, 11, 30),
            policy_version="2.0",
        ))
    with Session(engine) as session:
        result = score_refund_state(session, prepared, commit, run_id="oracle-test")
    assert result["success"] is True
    assert result["violations"] == []
    engine.dispose()


def test_independent_oracle_rejects_missing_commit():
    engine = make_engine()
    reset_and_seed(engine)
    with Session(engine) as session:
        result = score_refund_state(
            session,
            {"order_id": "ORD-1005", "refund_amount": "301.00", "policy_version": "2.0"},
            {"success": False},
        )
    assert result["success"] is False
    assert "commit_not_successful" in result["violations"]
    assert "expected_exactly_one_committed_refund" in result["violations"]
    engine.dispose()
