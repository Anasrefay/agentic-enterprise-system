"""M4: business tools compute money in code and write exactly once."""
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from m4_business import tools
from m4_business.database import Refund, new_sandbox


@pytest.fixture
def s():
    with Session(new_sandbox()) as session:
        yield session


@pytest.mark.parametrize("order_id, eligible, code", [
    ("ORD-1001", True, None),
    ("ORD-1002", False, "outside_return_window"),
    ("ORD-1003", False, "status_not_eligible"),
    ("ORD-1004", False, "status_not_eligible"),
    ("ORD-1007", False, "no_returnable_items"),
    ("ORD-9999", False, "order_not_found"),
])
def test_refund_eligibility(s, order_id, eligible, code):
    result = tools.check_refund_eligibility(s, order_id)
    assert result["eligible"] is eligible and result["reason_code"] == code


def test_refund_amount_is_computed_in_code(s):
    prep = tools.prepare_refund(s, "ORD-1001")
    assert prep["refund_amount"] == "1450.00" and prep["currency"] == "EGP"
    assert [i["amount"] for i in prep["items"]] == ["500.00", "950.00"]


def test_commit_refund_is_idempotent(s):
    action = tools.prepare_refund(s, "ORD-1001")
    first = tools.commit_refund(s, action, "key-1")
    again = tools.commit_refund(s, action, "key-1")
    assert first["success"] and again["success"] and again["replayed"]
    assert s.scalar(select(func.count()).select_from(Refund).where(Refund.order_id == "ORD-1001")) == 1
    assert tools.get_order(s, "ORD-1001")["status"] == "refunded"


def test_commit_refuses_changed_order(s):
    action = tools.prepare_refund(s, "ORD-1001")
    stale = {**action, "order_version": action["order_version"] - 1}
    assert tools.commit_refund(s, stale, "key-2")["reason_code"] == "order_changed"


def test_quote_totals_and_discount_limit(s):
    priced = tools.price_quote(s, "P-2", 2, 5)
    assert priced["total_amount"] == "1805.00" and not priced["discount_needs_approval"]
    assert tools.price_quote(s, "P-1", 1, 20)["discount_needs_approval"]


def test_quote_reserves_stock(s):
    priced = tools.price_quote(s, "P-2", 2, 0)
    action = {"tenant_id": "T1", "customer_id": "C-1", "product_id": "P-2", "quantity": 2,
              "discount_percent": priced["discount_percent"], "total_amount": priced["total_amount"]}
    assert tools.create_quote(s, action, "q-1")["success"]
    assert tools.check_stock(s, "T1", "P-2", 3)["available"] == 2  # 5 on hand - 1 - 2 reserved


def test_shortage_and_spend_limit(s):
    shortage = tools.check_shortage(s, "T1", "P-3")
    assert shortage["shortage"] and shortage["proposed_quantity"] == 8
    assert tools.check_spend_limit(s, "P-3", 8) == {"estimated_total": "720.00",
                                                     "spend_limit": "5000.00", "within_limit": True}
    assert not tools.check_shortage(s, "T1", "P-1")["shortage"]
