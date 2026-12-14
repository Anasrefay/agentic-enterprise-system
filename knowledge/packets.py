from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from knowledge.evidence import DEFAULT_TENANT_ID
from knowledge.fact import FactSource
from knowledge.ledger import FactLedger

PACKET_SCHEMA_VERSION = "1.0"


class Role(str, Enum):
    SUPPORT = "support"
    SALES = "sales"
    OPERATIONS = "operations"
    FINANCE = "finance"


ROLE_SOURCES: dict[Role, frozenset[str]] = {
    Role.SUPPORT: frozenset({
        "customers", "orders", "refund-policy", "cancellation-policy", "glossary",
        "exchange-policy", "approval-policy", "shipping-policy", "pickup-policy",
        "tenant-data-policy",
    }),
    Role.SALES: frozenset({
        "customers", "products", "orders", "order_items", "quote-policy",
        "inventory-policy", "exchange-policy", "tenant-data-policy",
    }),
    Role.OPERATIONS: frozenset({
        "orders", "order_items", "products", "shipping-policy", "inventory-policy",
        "replenishment-policy", "approval-policy", "pickup-policy", "tenant-data-policy",
    }),
    Role.FINANCE: frozenset({
        "orders", "order_items", "refunds", "refund_items", "invoices", "ledger_entries",
        "business_rules", "refund-policy", "approval-policy", "quote-policy",
        "replenishment-policy", "tenant-data-policy",
    }),
}


class PacketFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fact_id: str
    claim: str
    source_type: FactSource
    source_ref: str
    version: int
    confidence: float


class ContextPacket(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = PACKET_SCHEMA_VERSION
    role: Role
    tenant_id: str
    facts: tuple[PacketFact, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    approvals: tuple[str, ...] = ()
    dependency_refs: tuple[str, ...] = ()
    dropped_fact_ids: tuple[str, ...] = ()

    def size(self) -> int:
        return len(self.model_dump_json())


def _source_key(source_type: FactSource, source_ref: str) -> str:
    return source_ref.split(":", 1)[0]


def build_packet(
    ledger: FactLedger,
    role: Role | str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    constraints: tuple[str, ...] | list[str] = (),
    approvals: tuple[str, ...] | list[str] = (),
    dependency_refs: tuple[str, ...] | list[str] = (),
    include_fact_ids: tuple[str, ...] | list[str] = (),
    max_chars: int | None = None,
) -> ContextPacket:
    role = Role(role)
    allowed = ROLE_SOURCES[role]
    forced = set(include_fact_ids)
    deps = set(dependency_refs)

    chosen = []
    for entry in ledger.active(tenant_id):
        fact = entry.fact
        if fact.fact_id in forced:
            pass
        elif fact.source_type is FactSource.STEP:
            if fact.source_ref not in deps:
                continue
        elif _source_key(fact.source_type, fact.source_ref) not in allowed:
            continue
        chosen.append(entry)
    chosen.sort(key=lambda e: (e.fact.fact_id not in forced, -e.fact.confidence, e.fact.fact_id))

    def make(entries, dropped=()):
        facts = tuple(
            PacketFact(fact_id=e.fact.fact_id, claim=e.fact.claim, source_type=e.fact.source_type,
                       source_ref=e.fact.source_ref, version=e.version, confidence=e.fact.confidence)
            for e in entries
        )
        evidence = tuple(sorted({f.source_ref for f in facts if f.source_type is FactSource.EVIDENCE}))
        return ContextPacket(
            role=role, tenant_id=tenant_id, facts=facts, evidence_ids=evidence,
            constraints=tuple(constraints), approvals=tuple(approvals),
            dependency_refs=tuple(dependency_refs), dropped_fact_ids=tuple(dropped),
        )

    if max_chars is None:
        return make(chosen)
    kept = list(chosen)
    while kept and make(kept).size() > max_chars:
        kept.pop()
    dropped = [e.fact.fact_id for e in chosen[len(kept):]]
    return make(kept, dropped)


def missing_protected(
    packet: ContextPacket,
    constraints: tuple[str, ...] | list[str] = (),
    approvals: tuple[str, ...] | list[str] = (),
    dependency_refs: tuple[str, ...] | list[str] = (),
) -> list[str]:
    lost = []
    for label, wanted, have in (
        ("constraint", constraints, packet.constraints),
        ("approval", approvals, packet.approvals),
        ("dependency_ref", dependency_refs, packet.dependency_refs),
    ):
        lost += [f"{label}: {item}" for item in wanted if item not in have]
    return lost


def stale_for(packet: ContextPacket, ledger: FactLedger) -> list[str]:
    return [f.fact_id for f in packet.facts if ledger.get(f.fact_id) is None]