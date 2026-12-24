"""M4: business tools compute money in code and write exactly once."""
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from decimal import Decimal

from m4_business import tools
from m4_business.database import (
    Refund, RefundItem, OrderItem, Product, Order,
    Invoice, BusinessRule, Inventory, new_sandbox,
     Operation, PurchaseProposal
)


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

def test_seed_has_eight_products(s):
    assert s.scalar(select(func.count()).select_from(Product)) == 8


def test_seed_has_orders_for_both_tenants(s):
    total = s.scalar(select(func.count()).select_from(Order))
    assert 40 <= total <= 60

    tenants = set(s.scalars(select(Order.tenant_id)).all())
    assert tenants == {"T1", "T2"}


def test_new_business_rules_are_seeded(s):
    expected_rules = {
        "coverage_days": "30",
        "refund_rate_warning": "0.20",
        "repeat_refund_customer": "2",
        "dead_stock_days": "60",
    }

    for rule_name, expected_value in expected_rules.items():
        rule = s.get(BusinessRule, rule_name)
        assert rule is not None
        assert rule.value == expected_value


def test_seed_has_seven_refunds(s):
    assert s.scalar(select(func.count()).select_from(Refund)) == 7


def test_six_refunds_are_linked_to_wireless_earbuds(s):
    count = s.scalar(
        select(func.count())
        .select_from(RefundItem)
        .join(OrderItem, RefundItem.order_item_id == OrderItem.order_item_id)
        .where(OrderItem.product_id == "P-5")
    )

    assert count == 6


def test_invoice_refund_mismatch_is_seeded(s):
    invoice = s.scalar(
        select(Invoice).where(Invoice.order_id == "ORD-3016")
    )

    refund = s.scalar(
        select(Refund).where(Refund.order_id == "ORD-3016")
    )

    assert invoice is not None
    assert refund is not None
    assert invoice.refunded_amount == "650.00"
    assert refund.amount == "700.00"


def test_fast_and_slow_selling_products_are_seeded(s):
    p5_sales = s.scalar(
        select(func.count())
        .select_from(OrderItem)
        .where(OrderItem.product_id == "P-5")
    )

    p8_sales = s.scalar(
        select(func.count())
        .select_from(OrderItem)
        .where(OrderItem.product_id == "P-8")
    )

    assert p5_sales > 0
    assert p8_sales == 0


def test_slow_selling_product_has_inventory(s):
    inventory = s.scalar(
        select(Inventory).where(Inventory.product_id == "P-8")
    )

    assert inventory is not None
    assert inventory.on_hand > 0


def test_check_stock_levels(s):
    stock = tools.check_stock_levels(s, "T1")

    assert len(stock) == 8

    p3 = next(row for row in stock if row["product_id"] == "P-3")

    assert p3["on_hand"] == 2
    assert p3["reserved"] == 0
    assert p3["available"] == 2
    assert p3["supplier_cost"] == "90.00"


def test_get_sales_rates(s):
    sales = tools.get_sales_rates(s, "T1")

    p1 = next(row for row in sales if row["product_id"] == "P-1")
    p3 = next(row for row in sales if row["product_id"] == "P-3")
    p8 = next(row for row in sales if row["product_id"] == "P-8")

    assert p1["units_sold_last_30_days"] == 3
    assert p1["daily_rate"] ==  "0.100000"

    assert p3["units_sold_last_30_days"] == 2
    assert p3["daily_rate"] == "0.066667"

    assert p8["units_sold_last_30_days"] == 0
    assert p8["daily_rate"] == "0.000000"


def test_build_restock_plan(s):
    plan = tools.build_restock_plan(s, "T1")

    lines = plan["lines"]

    p4 = next(line for line in lines if line["product_id"] == "P-4")
    p3 = next(line for line in lines if line["product_id"] == "P-3")

    assert p4["days_left"] == "0.00"
    assert p4["quantity"] == 10
    assert p4["estimated_total"] == "3000.00"

    assert p3["days_left"] == "30.00"
    assert p3["quantity"] == 8
    assert p3["estimated_total"] == "720.00"

    assert lines.index(p4) < lines.index(p3)

    assert p4["status"] == "approved"
    assert p3["status"] == "approved"
    assert Decimal(plan["estimated_total"]) <= Decimal(plan["spend_limit"])


def test_create_restock_proposals_is_idempotent(s):
    action = {
        "tenant_id": "T1",
        "lines": [
            {
                "product_id": "P-1",
                "quantity": 2,
                "estimated_total": "300.00",
                "status": "approved",
            },
            {
                "product_id": "P-2",
                "quantity": 1,
                "estimated_total": "600.00",
                "status": "approved",
            },
        ],
    }

    first = tools.create_restock_proposals(s, action, "restock-key-1")
    second = tools.create_restock_proposals(s, action, "restock-key-1")

    assert first["success"]
    assert first["proposal_count"] == 2
    assert second["success"]
    assert second["replayed"]

    assert s.scalar(
        select(func.count()).select_from(PurchaseProposal)
    ) == 2

    assert s.scalar(
        select(func.count()).select_from(Operation)
        .where(Operation.idempotency_key == "restock-key-1")
    ) == 1
