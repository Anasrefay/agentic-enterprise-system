from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    approver_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    action_hash: str = Field(min_length=64, max_length=64)
    policy_version: str = Field(min_length=1)
    order_version: int = Field(ge=1)
    expires_at: datetime


def action_hash(prepared: dict[str, Any]) -> str:
    """Hash the exact prepared refund fields that determine the write."""
    payload = {
        "tenant_id": prepared.get("tenant_id", ""),
        "order_id": prepared["order_id"],
        "order_version": prepared["order_version"],
        "policy_version": prepared["policy_version"],
        "items": sorted(
            [{"order_item_id": i["order_item_id"], "quantity": i["quantity"]}
             for i in prepared["items"]],
            key=lambda item: item["order_item_id"],
        ),
        "refund_amount": prepared["refund_amount"],
        "currency": prepared["currency"],
        "evidence_ids": sorted(prepared.get("evidence_ids", [])),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def validate_approval(approval: Approval | dict, prepared: dict, *,
                      tenant_id: str, now: datetime | None = None) -> bool:
    """Fail closed unless the approval matches the exact current prepared action."""
    try:
        item = approval if isinstance(approval, Approval) else Approval.model_validate(approval)
        current_time = now or datetime.now(timezone.utc)
        expiry = item.expires_at
        if expiry.tzinfo is None:
            return False
        return all((
            item.tenant_id == tenant_id,
            item.action_hash == action_hash(prepared),
            item.policy_version == prepared["policy_version"],
            item.order_version == prepared["order_version"],
            expiry > current_time,
        ))
    except (KeyError, TypeError, ValueError):
        return False


def make_approval_gate(prepared_for_node: Callable[[Any, Any], dict | None]):
    """Build the Executor-compatible async gate; absence of approval always denies."""
    async def gate(node, state) -> bool:
        prepared = prepared_for_node(node, state)
        if not isinstance(prepared, dict):
            return False
        context = state.request.context
        approval = context.get("approvals", {}).get(node.node_id)
        tenant_id = getattr(state.request, "tenant_id", None) or context.get("tenant_id", "default")
        return validate_approval(approval, prepared, tenant_id=tenant_id)
    return gate
