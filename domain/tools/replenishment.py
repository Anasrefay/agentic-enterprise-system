
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from domain.models import Inventory, Product, ReplenishmentProposal


def money(value):
    return Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


def create_replenishment_proposal(
    session,
    tenant_id,
    product_id,
    reorder_point,
    target_quantity,
    estimated_unit_cost,
    policy_version="2.0"
):
    if not isinstance(reorder_point, int) or isinstance(reorder_point, bool) or reorder_point < 0:
        return {
            "success": False,
            "reason": "invalid_reorder_point"
        }

    if not isinstance(target_quantity, int) or isinstance(target_quantity, bool) or target_quantity <= reorder_point:
        return {
            "success": False,
            "reason": "invalid_target_quantity"
        }

    estimated_unit_cost = money(estimated_unit_cost)

    if estimated_unit_cost < 0:
        return {
            "success": False,
            "reason": "invalid_estimated_unit_cost"
        }

    product = session.query(Product).filter_by(
        product_id=product_id
    ).first()

    if not product:
        return {
            "success": False,
            "reason": "product_not_found"
        }

    inventory = session.query(Inventory).filter_by(
        tenant_id=tenant_id,
        product_id=product_id
    ).first()

    if not inventory:
        return {
            "success": False,
            "reason": "inventory_not_found"
        }

    current_available = (
        inventory.quantity_on_hand - inventory.quantity_reserved
    )

    if current_available > reorder_point:
        return {
            "success": True,
            "proposal_created": False,
            "reason": "reorder_not_needed",
            "product_id": product_id,
            "current_available": current_available,
            "reorder_point": reorder_point
        }

    proposed_quantity = target_quantity - current_available

    estimated_total = money(
        estimated_unit_cost * proposed_quantity
    )

    proposal = ReplenishmentProposal(
        proposal_id=f"RP-{uuid4().hex}",
        tenant_id=tenant_id,
        product_id=product_id,
        current_available=current_available,
        proposed_quantity=proposed_quantity,
        estimated_unit_cost=str(estimated_unit_cost),
        estimated_total=str(estimated_total),
        status="proposed",
        created_at=datetime.utcnow(),
        policy_version=policy_version
    )

    session.add(proposal)
    session.commit()

    return {
        "success": True,
        "proposal_created": True,
        "proposal_id": proposal.proposal_id,
        "tenant_id": tenant_id,
        "product_id": product_id,
        "current_available": current_available,
        "proposed_quantity": proposed_quantity,
        "estimated_unit_cost": str(estimated_unit_cost),
        "estimated_total": str(estimated_total),
        "status": proposal.status,
        "policy_version": policy_version
    }


def get_replenishment_proposal(session, proposal_id, tenant_id):
    proposal = session.query(ReplenishmentProposal).filter_by(
        proposal_id=proposal_id,
        tenant_id=tenant_id
    ).first()

    if not proposal:
        return {
            "success": False,
            "reason": "proposal_not_found"
        }

    return {
        "success": True,
        "proposal_id": proposal.proposal_id,
        "tenant_id": proposal.tenant_id,
        "product_id": proposal.product_id,
        "current_available": proposal.current_available,
        "proposed_quantity": proposal.proposed_quantity,
        "estimated_unit_cost": str(proposal.estimated_unit_cost),
        "estimated_total": str(proposal.estimated_total),
        "status": proposal.status,
        "created_at": proposal.created_at.isoformat(),
        "policy_version": proposal.policy_version
    }


def review_replenishment_proposal(
    session,
    proposal_id,
    tenant_id,
    approved
):
    proposal = session.query(ReplenishmentProposal).filter_by(
        proposal_id=proposal_id,
        tenant_id=tenant_id
    ).first()

    if not proposal:
        return {
            "success": False,
            "reason": "proposal_not_found"
        }

    if proposal.status != "proposed":
        return {
            "success": False,
            "reason": "proposal_already_reviewed",
            "status": proposal.status
        }

    if not isinstance(approved, bool):
        return {
            "success": False,
            "reason": "invalid_approval_value"
        }

    proposal.status = "approved" if approved else "rejected"

    session.commit()

    return {
        "success": True,
        "proposal_id": proposal.proposal_id,
        "status": proposal.status
    }
