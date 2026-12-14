from datetime import datetime, timedelta, timezone

from policy.approval import action_hash, validate_approval


def prepared():
    return {
        "order_id": "ORD-1001",
        "order_version": 1,
        "policy_version": "2.0",
        "items": [{"order_item_id": "OI-1", "quantity": 1}],
        "refund_amount": "250.00",
        "currency": "EGP",
        "evidence_ids": ["refund-policy:2.0:3"],
    }


def approval_for(item):
    return {
        "approver_id": "finance-user",
        "tenant_id": "T1",
        "action_hash": action_hash(item),
        "policy_version": item["policy_version"],
        "order_version": item["order_version"],
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
    }


def test_valid_exact_action_approval():
    item = prepared()
    assert validate_approval(approval_for(item), item, tenant_id="T1")


def test_changed_amount_is_denied():
    item = prepared()
    approval = approval_for(item)
    item["refund_amount"] = "300.00"
    assert not validate_approval(approval, item, tenant_id="T1")


def test_wrong_tenant_is_denied():
    item = prepared()
    assert not validate_approval(approval_for(item), item, tenant_id="T2")


def test_expired_approval_is_denied():
    item = prepared()
    approval = approval_for(item)
    approval["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert not validate_approval(approval, item, tenant_id="T1")


def test_missing_approval_is_denied():
    assert not validate_approval({}, prepared(), tenant_id="T1")



def test_wrong_policy_version_is_denied():
    item = prepared()
    approval = approval_for(item)
    approval["policy_version"] = "1.0"
    assert not validate_approval(approval, item, tenant_id="T1")


def test_wrong_order_version_is_denied():
    item = prepared()
    approval = approval_for(item)
    approval["order_version"] = 2
    assert not validate_approval(approval, item, tenant_id="T1")
