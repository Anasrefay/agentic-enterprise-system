import pytest

pytest.importorskip("pydantic")

from knowledge.adapters import (
    classify_source, ingest_step_result, make_fact_id, to_fact_record, to_orchestration_fact,
)
from knowledge.fact import FactSource
from knowledge.ledger import FactLedger, ProvenanceError
from orchestration.contracts.step_result import Fact, StepResult, StepStatus


def test_classify_source():
    assert classify_source("refund-policy:2.0:3") is FactSource.EVIDENCE
    assert classify_source("orders:ORD-1001") is FactSource.RECORD
    assert classify_source("node-eligibility") is FactSource.STEP
    assert classify_source("https://example.com/a:b") is FactSource.STEP
    assert classify_source("notatable:X1") is FactSource.STEP


def test_round_trip():
    original = Fact(claim="window is 14 days", source="refund-policy:2.0:3",
                    confidence=0.9, evidence="refund-policy:2.0:3")
    record = to_fact_record(original, "n1")
    assert record.source_type is FactSource.EVIDENCE
    back = to_orchestration_fact(record)
    assert back.claim == original.claim and back.source == original.source
    assert back.evidence == "refund-policy:2.0:3"


def test_record_fact_has_no_evidence_field():
    record = to_fact_record(Fact(claim="total 250", source="orders:ORD-1001", confidence=1.0), "n1")
    assert to_orchestration_fact(record).evidence is None


def test_fact_id_is_stable_and_depends_on_content():
    assert make_fact_id("n1", "a", "s") == make_fact_id("n1", "a", "s")
    assert make_fact_id("n1", "a", "s") != make_fact_id("n1", "b", "s")
    assert make_fact_id("n1", "a", "s") != make_fact_id("n2", "a", "s")


def test_ingest_step_result_adds_facts_once():
    facts = (Fact(claim="window is 14 days", source="refund-policy:2.0:3", confidence=1.0),
             Fact(claim="order delivered", source="orders:ORD-1001", confidence=1.0))
    result = StepResult(node_id="n1", status=StepStatus.SUCCESS, facts=facts)
    ledger = FactLedger()
    assert len(ingest_step_result(ledger, result)) == 2
    assert len(ingest_step_result(ledger, result)) == 2
    assert len(ledger.active()) == 2


def test_ingest_rejects_unknown_evidence_when_checker_given():
    result = StepResult(node_id="n1", status=StepStatus.SUCCESS, facts=(
        Fact(claim="x", source="refund-policy:9.9:1", confidence=1.0),))
    ledger = FactLedger(evidence_exists=lambda ref: False)
    with pytest.raises(ProvenanceError):
        ingest_step_result(ledger, result)