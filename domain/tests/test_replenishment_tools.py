
import pytest
from sqlalchemy.orm import Session

from domain.db import make_engine
from domain.seed import reset_and_seed
from domain.tools.replenishment import (
    create_replenishment_proposal,
    get_replenishment_proposal,
    review_replenishment_proposal
)


@pytest.fixture
def session():
    engine = make_engine()
    reset_and_seed(engine)

    with Session(engine) as db_session:
        yield db_session

    engine.dispose()


def test_create_replenishment_proposal(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    assert result["success"] is True
    assert result["proposal_created"] is True
    assert result["current_available"] == 0
    assert result["proposed_quantity"] == 10
    assert result["estimated_total"] == "500.00"
    assert result["status"] == "proposed"


def test_replenishment_quantity_calculation(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-3",
        reorder_point=3,
        target_quantity=10,
        estimated_unit_cost=100
    )

    assert result["success"] is True
    assert result["current_available"] == 2
    assert result["proposed_quantity"] == 8
    assert result["estimated_total"] == "800.00"


def test_reorder_not_needed(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-1",
        reorder_point=5,
        target_quantity=10,
        estimated_unit_cost=100
    )

    assert result["success"] is True
    assert result["proposal_created"] is False
    assert result["reason"] == "reorder_not_needed"


def test_reject_unknown_product(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-999",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    assert result["success"] is False
    assert result["reason"] == "product_not_found"


def test_reject_missing_inventory(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T3",
        product_id="P-1",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    assert result["success"] is False
    assert result["reason"] == "inventory_not_found"


def test_reject_invalid_reorder_point(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-1",
        reorder_point=-1,
        target_quantity=10,
        estimated_unit_cost=50
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_reorder_point"


def test_reject_invalid_target_quantity(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-1",
        reorder_point=5,
        target_quantity=5,
        estimated_unit_cost=50
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_target_quantity"


def test_reject_negative_unit_cost(session):
    result = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=-50
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_estimated_unit_cost"


def test_get_existing_proposal(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    result = get_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1"
    )

    assert result["success"] is True
    assert result["proposal_id"] == created["proposal_id"]
    assert result["proposed_quantity"] == 10


def test_get_non_existing_proposal(session):
    result = get_replenishment_proposal(
        session,
        "RP-999",
        "T1"
    )

    assert result["success"] is False
    assert result["reason"] == "proposal_not_found"


def test_approve_replenishment_proposal(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    result = review_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1",
        approved=True
    )

    assert result["success"] is True
    assert result["status"] == "approved"


def test_reject_replenishment_proposal(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    result = review_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1",
        approved=False
    )

    assert result["success"] is True
    assert result["status"] == "rejected"


def test_cannot_review_proposal_twice(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    review_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1",
        approved=True
    )

    result = review_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1",
        approved=False
    )

    assert result["success"] is False
    assert result["reason"] == "proposal_already_reviewed"


def test_invalid_approval_value(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    result = review_replenishment_proposal(
        session,
        created["proposal_id"],
        "T1",
        approved="yes"
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_approval_value"


def test_proposal_tenant_isolation(session):
    created = create_replenishment_proposal(
        session,
        tenant_id="T1",
        product_id="P-4",
        reorder_point=2,
        target_quantity=10,
        estimated_unit_cost=50
    )

    result = get_replenishment_proposal(
        session,
        created["proposal_id"],
        "T2"
    )

    assert result["success"] is False
    assert result["reason"] == "proposal_not_found"
