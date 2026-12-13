import pytest

from knowledge.evidence import Authority
from knowledge.fact import FactRecord, FactSource
from knowledge.ledger import FactLedger
from knowledge.packets import ROLE_SOURCES, Role, build_packet, missing_protected, stale_for
from knowledge.parser import load_corpus

CONSTRAINTS = ["customer wants a partial refund", "refund must go to the original card"]
APPROVALS = ["approval:AP-7"]
DEPS = ["node-eligibility"]


def fact(fact_id, ref, source, confidence=1.0, claim=None, tenant="default", depends_on=()):
    return FactRecord(fact_id=fact_id, tenant_id=tenant, claim=claim or f"claim {fact_id}",
                      source_type=source, source_ref=ref, confidence=confidence,
                      depends_on=tuple(depends_on))


@pytest.fixture
def ledger():
    ledger = FactLedger()
    ledger.add(fact("order", "orders:ORD-1001", FactSource.RECORD))
    ledger.add(fact("stock", "products:P-1", FactSource.RECORD))
    ledger.add(fact("refund", "refunds:R-1", FactSource.RECORD))
    ledger.add(fact("window", "refund-policy:2.0:3", FactSource.EVIDENCE))
    ledger.add(fact("ship", "shipping-policy:1.0:3", FactSource.EVIDENCE))
    ledger.add(fact("elig", "node-eligibility", FactSource.STEP))
    ledger.add(fact("noise", "node-other", FactSource.STEP))
    return ledger


def ids(packet):
    return {f.fact_id for f in packet.facts}


def test_roles_receive_different_facts(ledger):
    assert ids(build_packet(ledger, Role.SUPPORT)) == {"order", "window", "ship"}
    assert ids(build_packet(ledger, Role.OPERATIONS)) == {"order", "stock", "ship"}
    assert ids(build_packet(ledger, Role.FINANCE)) == {"order", "refund", "window"}
    assert ids(build_packet(ledger, Role.SALES)) == {"order", "stock"}


def test_step_facts_only_through_dependency_refs(ledger):
    packet = build_packet(ledger, "finance", dependency_refs=DEPS)
    assert "elig" in ids(packet)
    assert "noise" not in ids(packet)


def test_evidence_ids_listed(ledger):
    packet = build_packet(ledger, Role.FINANCE)
    assert packet.evidence_ids == ("refund-policy:2.0:3",)


def test_inactive_facts_never_included(ledger):
    ledger.invalidate("order", "order cancelled")
    assert "order" not in ids(build_packet(ledger, Role.SUPPORT))


def test_other_tenant_facts_never_included(ledger):
    ledger.add(fact("secret", "orders:ORD-9", FactSource.RECORD, tenant="T2"))
    assert "secret" not in ids(build_packet(ledger, Role.SUPPORT, "default"))
    assert ids(build_packet(ledger, Role.SUPPORT, "T2")) == {"secret"}


def test_protected_fields_pass_through(ledger):
    packet = build_packet(ledger, Role.FINANCE, constraints=CONSTRAINTS,
                          approvals=APPROVALS, dependency_refs=DEPS)
    assert missing_protected(packet, CONSTRAINTS, APPROVALS, DEPS) == []


def test_protected_fields_survive_tight_size_limit(ledger):
    full = build_packet(ledger, Role.FINANCE, constraints=CONSTRAINTS,
                        approvals=APPROVALS, dependency_refs=DEPS)
    tight = build_packet(ledger, Role.FINANCE, constraints=CONSTRAINTS, approvals=APPROVALS,
                         dependency_refs=DEPS, max_chars=1)
    assert tight.facts == ()
    assert set(tight.dropped_fact_ids) == ids(full)
    assert missing_protected(tight, CONSTRAINTS, APPROVALS, DEPS) == []
    assert tight.size() < full.size()


def test_size_limit_drops_lowest_confidence_first():
    ledger = FactLedger()
    ledger.add(fact("high", "orders:A", FactSource.RECORD, confidence=0.9))
    ledger.add(fact("low", "orders:B", FactSource.RECORD, confidence=0.1))
    both = build_packet(ledger, Role.SUPPORT)
    one = build_packet(ledger, Role.SUPPORT, max_chars=both.size() - 1)
    assert ids(one) == {"high"}
    assert one.dropped_fact_ids == ("low",)


def test_include_fact_ids_forces_a_fact_and_keeps_it_first_under_limit(ledger):
    packet = build_packet(ledger, Role.SALES, include_fact_ids=["window"])
    assert "window" in ids(packet)
    assert packet.facts[0].fact_id == "window"


def test_packet_is_deterministic(ledger):
    a = build_packet(ledger, Role.FINANCE, constraints=CONSTRAINTS)
    b = build_packet(ledger, Role.FINANCE, constraints=CONSTRAINTS)
    assert a.model_dump_json() == b.model_dump_json()


def test_missing_protected_reports_lost_items(ledger):
    packet = build_packet(ledger, Role.SUPPORT, constraints=CONSTRAINTS[:1])
    lost = missing_protected(packet, CONSTRAINTS, APPROVALS, DEPS)
    assert "constraint: refund must go to the original card" in lost
    assert "approval: approval:AP-7" in lost
    assert "dependency_ref: node-eligibility" in lost


def test_stale_packet_detected_after_revision(ledger):
    packet = build_packet(ledger, Role.SUPPORT)
    assert stale_for(packet, ledger) == []
    ledger.invalidate("order", "order changed")
    assert stale_for(packet, ledger) == ["order"]


def test_every_role_has_sources():
    assert set(ROLE_SOURCES) == set(Role)


def test_every_non_summary_policy_document_reaches_at_least_one_role():
    documents = {e.doc_id for e in load_corpus() if e.authority is not Authority.SUMMARY}
    reachable = set().union(*ROLE_SOURCES.values())
    assert documents <= reachable


def test_summary_documents_never_reach_a_role():
    summaries = {e.doc_id for e in load_corpus() if e.authority is Authority.SUMMARY}
    reachable = set().union(*ROLE_SOURCES.values())
    assert not summaries & reachable


def test_approval_policy_fact_reaches_support_and_finance(ledger):
    ledger.add(fact("approval", "approval-policy:1.0:4", FactSource.EVIDENCE))
    assert "approval" in ids(build_packet(ledger, Role.SUPPORT))
    assert "approval" in ids(build_packet(ledger, Role.FINANCE))
    assert "approval" not in ids(build_packet(ledger, Role.SALES))
