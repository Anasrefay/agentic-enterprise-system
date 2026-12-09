from datetime import date

import pytest

from knowledge.fact import FactRecord, FactSource
from knowledge.ledger import (
    AuthorityError, DependencyError, FactLedger, FactStatus, LedgerError,
    ProvenanceError, fact_from_evidence,
)
from knowledge.parser import load_corpus


def record(fact_id, claim="x", ref="orders:ORD-1", depends_on=(), source=FactSource.RECORD, tenant="default"):
    return FactRecord(fact_id=fact_id, tenant_id=tenant, claim=claim, source_type=source,
                      source_ref=ref, confidence=1.0, depends_on=tuple(depends_on))


def step(fact_id, claim="x", ref="node-1", depends_on=()):
    return record(fact_id, claim, ref, depends_on, FactSource.STEP)


def evidence_fact(fact_id, ref="refund-policy:2.0:3", depends_on=()):
    return record(fact_id, "window is 14 days", ref, depends_on, FactSource.EVIDENCE)


def test_revised_quantity_invalidates_quote_and_approval():
    ledger = FactLedger()
    ledger.add(record("qty", "quantity is 2", "order_items:OI-1"))
    ledger.add(step("quote", "quote total 500.00", depends_on=["qty"]))
    ledger.add(step("approval", "quote approved", ref="node-2", depends_on=["quote"]))

    ledger.revise(record("qty", "quantity is 3", "order_items:OI-1"))

    assert ledger.get("quote") is None
    assert ledger.get("approval") is None
    assert ledger.entry("quote").status is FactStatus.INVALIDATED
    assert "qty" in ledger.entry("approval").reason or "quote" in ledger.entry("approval").reason
    assert ledger.get("qty").claim == "quantity is 3"


def test_revise_keeps_history_and_versions():
    ledger = FactLedger()
    ledger.add(record("qty", "quantity is 2", "order_items:OI-1"))
    ledger.revise(record("qty", "quantity is 3", "order_items:OI-1"))
    history = ledger.history("qty")
    assert [e.version for e in history] == [1, 2]
    assert [e.status for e in history] == [FactStatus.SUPERSEDED, FactStatus.ACTIVE]
    assert history[0].fact.claim == "quantity is 2"


def test_invalidated_fact_can_be_added_again_as_new_version():
    ledger = FactLedger()
    ledger.add(record("qty", "quantity is 2", "order_items:OI-1"))
    ledger.add(step("quote", "total 500", depends_on=["qty"]))
    ledger.revise(record("qty", "quantity is 3", "order_items:OI-1"))
    ledger.add(step("quote", "total 750", depends_on=["qty"]))
    assert ledger.get("quote").claim == "total 750"
    assert ledger.entry("quote").version == 2


def test_cascade_reaches_indirect_dependents_only():
    ledger = FactLedger()
    ledger.add(record("a"))
    ledger.add(step("b", depends_on=["a"]))
    ledger.add(step("c", ref="node-2", depends_on=["b"]))
    ledger.add(record("other", ref="orders:ORD-2"))
    assert ledger.dependents("a") == ["b", "c"]
    changed = ledger.invalidate("a", "order cancelled")
    assert changed == ["a", "b", "c"]
    assert ledger.get("other") is not None


def test_fact_expires_with_its_policy():
    old = next(e for e in load_corpus() if e.evidence_id == "refund-policy:1.0:3")
    fact, valid_until = fact_from_evidence(old, "window is 30 days from order date")
    assert valid_until == date(2025, 12, 31)

    ledger = FactLedger()
    ledger.add(fact, valid_until=valid_until)
    ledger.add(step("decision", "refund allowed", depends_on=[fact.fact_id]))

    assert ledger.expire(date(2025, 12, 31)) == []
    assert ledger.expire(date(2026, 1, 1)) == [fact.fact_id, "decision"]
    assert ledger.entry(fact.fact_id).status is FactStatus.EXPIRED
    assert ledger.entry("decision").status is FactStatus.INVALIDATED
    assert ledger.active() == []


def test_open_ended_policy_never_expires():
    current = next(e for e in load_corpus() if e.evidence_id == "refund-policy:2.0:3")
    fact, valid_until = fact_from_evidence(current, "window is 14 days")
    assert valid_until is None
    ledger = FactLedger()
    ledger.add(fact, valid_until=valid_until)
    assert ledger.expire(date(2040, 1, 1)) == []


def test_evidence_fact_must_look_like_an_evidence_id():
    with pytest.raises(ProvenanceError):
        FactLedger().add(evidence_fact("f", ref="refund-policy"))


def test_evidence_fact_must_exist_when_checker_given():
    known = {e.evidence_id for e in load_corpus()}
    ledger = FactLedger(evidence_exists=known.__contains__)
    ledger.add(evidence_fact("ok", ref="refund-policy:2.0:3"))
    with pytest.raises(ProvenanceError):
        ledger.add(evidence_fact("bad", ref="refund-policy:9.9:1"))


def test_record_fact_must_look_like_table_and_id():
    with pytest.raises(ProvenanceError):
        FactLedger().add(record("f", ref="orders"))


def test_unknown_dependency_rejected():
    with pytest.raises(DependencyError):
        FactLedger().add(step("b", depends_on=["missing"]))


def test_dependency_on_inactive_fact_rejected():
    ledger = FactLedger()
    ledger.add(record("a"))
    ledger.invalidate("a", "withdrawn")
    with pytest.raises(DependencyError):
        ledger.add(step("b", depends_on=["a"]))


def test_dependency_across_tenants_rejected():
    ledger = FactLedger()
    ledger.add(record("a", tenant="T1"))
    with pytest.raises(DependencyError):
        ledger.add(step("b", depends_on=["a"], ))
    

def test_adding_active_fact_twice_rejected():
    ledger = FactLedger()
    ledger.add(record("a"))
    with pytest.raises(LedgerError):
        ledger.add(record("a"))


def test_revise_unknown_fact_rejected():
    with pytest.raises(LedgerError):
        FactLedger().revise(record("a"))


def test_revise_cannot_change_tenant():
    ledger = FactLedger()
    ledger.add(record("a", tenant="T1"))
    with pytest.raises(LedgerError):
        ledger.revise(record("a", tenant="T2"))


def test_generated_step_cannot_overwrite_record():
    ledger = FactLedger()
    ledger.add(record("total", "total is 250.00", "orders:ORD-1001"))
    with pytest.raises(AuthorityError):
        ledger.revise(step("total", "total is 999.00"))
    assert ledger.get("total").claim == "total is 250.00"


def test_record_can_overwrite_step():
    ledger = FactLedger()
    ledger.add(step("total", "total is about 250"))
    ledger.revise(record("total", "total is 250.00", "orders:ORD-1001"))
    assert ledger.get("total").source_type is FactSource.RECORD


def test_active_is_filtered_by_tenant():
    ledger = FactLedger()
    ledger.add(record("a", tenant="T1"))
    ledger.add(record("b", tenant="T2"))
    assert [e.fact.fact_id for e in ledger.active("T1")] == ["a"]
    assert len(ledger.active()) == 2