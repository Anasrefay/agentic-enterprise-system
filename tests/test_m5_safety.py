"""M5: approvals bind to the exact action, writes are guarded, recovery never duplicates."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.contracts import PlanStep, Request
from m4_business import tools
from m4_business.database import Refund, new_sandbox
from m5_safety import safety

REQ = Request(request_id="r1", text="refund ORD-1001", tenant_id="T1", actor_id="agent-T1")
COMMIT = PlanStep(step_id="commit", role="finance", action="commit_refund", side_effect="write")


@pytest.fixture
def env():
    engine = new_sandbox()
    with Session(engine) as s:
        action = tools.prepare_refund(s, "ORD-1001")
    return engine, action


def approve(action, approver="manager-T1", approved=True):
    return safety.record_approval(REQ, COMMIT, action, {"approved": approved, "approver_id": approver})


def refunds(engine):
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(Refund).where(Refund.order_id == "ORD-1001"))


def test_permissions_are_role_based():
    assert safety.check_permission(COMMIT) is None
    bad = PlanStep(step_id="x", role="support", action="commit_refund", side_effect="write")
    assert "not allowed" in safety.check_permission(bad)


def test_tenant_check():
    assert safety.check_tenant(REQ, "T1") is None
    assert "tenant violation" in safety.check_tenant(REQ, "T2")


def test_valid_approval(env):
    _, action = env
    assert safety.validate_approval(approve(action), REQ, COMMIT, action) is None


@pytest.mark.parametrize("change, message", [
    ({"refund_amount": "1.00"}, "exact action"),        # changed amount
    ({"order_version": 99}, "exact action"),            # changed state version
])
def test_changed_action_invalidates_approval(env, change, message):
    _, action = env
    approval = approve(action)
    assert message in safety.validate_approval(approval, REQ, COMMIT, {**action, **change})


def test_forged_refused_foreign_self_and_expired_approvals(env):
    _, action = env
    assert "refused" in safety.validate_approval(approve(action, approved=False), REQ, COMMIT, action)
    assert "not an approver" in safety.validate_approval(approve(action, "manager-T2"), REQ, COMMIT, action)
    assert "not an approver" in safety.validate_approval(approve(action, "agent-T1"), REQ, COMMIT, action)
    expired = approve(action).model_copy(update={"expires_at": datetime.now(timezone.utc) - timedelta(1)})
    assert "expired" in safety.validate_approval(expired, REQ, COMMIT, action)


def test_write_without_approval_is_blocked(env):
    engine, action = env
    result = safety.guarded_write(engine, REQ, COMMIT, action, approval=None)
    assert result["blocked"] and refunds(engine) == 0


def test_guarded_write_and_verification(env):
    engine, action = env
    result = safety.guarded_write(engine, REQ, COMMIT, action, approve(action))
    check = safety.verify_write(engine, COMMIT, action, result)
    assert result["success"] and check.passed and refunds(engine) == 1


def test_timeout_after_commit_never_creates_a_second_refund(env):
    engine, action = env
    result = safety.guarded_write(engine, REQ, COMMIT, action, approve(action),
                                  fault="timeout_after_commit")
    assert result["success"] and result["recovered"]
    # a blind replay of the same action is also harmless
    safety.guarded_write(engine, REQ, COMMIT, action, approve(action))
    assert refunds(engine) == 1
    assert safety.verify_write(engine, COMMIT, action, result).passed


def test_state_change_after_approval_stops_the_write(env):
    engine, action = env
    result = safety.guarded_write(engine, REQ, COMMIT, action, approve(action), fault="order_changed")
    assert not result["success"] and refunds(engine) == 0
