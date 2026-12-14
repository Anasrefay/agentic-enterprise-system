import hashlib
import re

from knowledge.evidence import DEFAULT_TENANT_ID
from knowledge.fact import FactRecord, FactSource
from knowledge.ledger import FactLedger, LedgerEntry

RECORD_TABLES = frozenset({
    "customers", "products", "orders", "order_items", "business_rules",
    "operations", "refunds", "refund_items", "invoices", "ledger_entries",
    "inventory", "reservations", "reservation_items", "quotes", "quote_items",
    "replenishment_proposals",
})
VERSION = re.compile(r"^\d+(\.\d+)*$")


def classify_source(source: str) -> FactSource:
    parts = source.split(":")
    if len(parts) == 3 and VERSION.match(parts[1]):
        return FactSource.EVIDENCE
    if len(parts) == 2 and parts[0] in RECORD_TABLES:
        return FactSource.RECORD
    return FactSource.STEP


def make_fact_id(node_id: str, claim: str, source: str) -> str:
    digest = hashlib.sha1(f"{claim}|{source}".encode("utf-8")).hexdigest()[:10]
    return f"{node_id}:{digest}"


def to_fact_record(fact, node_id: str, tenant_id: str = DEFAULT_TENANT_ID,
                   depends_on: tuple[str, ...] = ()) -> FactRecord:
    return FactRecord(
        fact_id=make_fact_id(node_id, fact.claim, fact.source),
        tenant_id=tenant_id,
        claim=fact.claim,
        source_type=classify_source(fact.source),
        source_ref=fact.source,
        confidence=fact.confidence,
        depends_on=tuple(depends_on),
    )


def to_orchestration_fact(record: FactRecord):
    from orchestration.contracts.step_result import Fact

    evidence = record.source_ref if record.source_type is FactSource.EVIDENCE else None
    return Fact(claim=record.claim, source=record.source_ref,
                confidence=record.confidence, evidence=evidence)


def ingest_step_result(ledger: FactLedger, result, tenant_id: str = DEFAULT_TENANT_ID,
                       depends_on: tuple[str, ...] = ()) -> list[LedgerEntry]:
    entries = []
    for fact in result.facts:
        record = to_fact_record(fact, result.node_id, tenant_id, depends_on)
        current = ledger.entry(record.fact_id)
        if current is not None and current.status.value == "active":
            entries.append(current)
        else:
            entries.append(ledger.add(record))
    return entries