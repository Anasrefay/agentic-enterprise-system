import ast
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select
from sqlalchemy.orm import Session

from domain.db import SANDBOX_TODAY, make_engine
from domain.models import Base, BusinessRule
from domain.seed import reset_and_seed
from domain.tools import check_return_policy
from knowledge.adapters import RECORD_TABLES
from knowledge.dense import HashingEmbedder
from knowledge.fact import FactRecord, FactSource
from knowledge.ledger import FactLedger, fact_from_evidence
from knowledge.packets import Role, build_packet
from knowledge.reason_codes import NO_POLICY, REASON_SECTIONS, evidence_id_for
from knowledge.retrieve import Retriever

ELIGIBLE = "Order is eligible for a refund."
OUTSIDE = "Order is outside the return window."
STATUS = "Order status is not eligible for a refund."
NO_ITEMS = "No returnable items remaining."

SCENARIOS = [
    ("ORD-1001", True, ELIGIBLE, {"refund-policy:2.0:2", "refund-policy:2.0:3"}),
    ("ORD-1005", True, ELIGIBLE, {"refund-policy:2.0:2", "refund-policy:2.0:3"}),
    ("ORD-1006", False, OUTSIDE, {"refund-policy:2.0:3"}),
    ("ORD-1002", False, OUTSIDE, {"refund-policy:2.0:3"}),
    ("ORD-1003", False, STATUS, {"refund-policy:2.0:2"}),
    ("ORD-1004", False, STATUS, {"refund-policy:2.0:2"}),
    ("ORD-1007", False, NO_ITEMS, {"refund-policy:2.0:2"}),
]
ORDER_IDS = [scenario[0] for scenario in SCENARIOS]
REJECTED = [s for s in SCENARIOS if not s[1]]
ACCEPTED = [s for s in SCENARIOS if s[1]]

REFUND_TOOLS = Path(__file__).resolve().parents[2] / "domain" / "tools" / "refund.py"
PLANNED_TABLES = set()


def emitted_reason_codes():
    tree = ast.parse(REFUND_TOOLS.read_text(encoding="utf-8"))
    codes = {
        value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant) and key.value == "reason_code"
        and isinstance(value, ast.Constant) and isinstance(value.value, str)
    }
    codes.update(
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "_failure"
        and node.args and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    )
    return codes


@pytest.fixture(scope="module")
def session():
    engine = make_engine()
    reset_and_seed(engine)
    with Session(engine) as db:
        yield db


@pytest.fixture(scope="module")
def retriever():
    return Retriever(embedder=HashingEmbedder())


@pytest.fixture(scope="module")
def rules(session):
    return {r.rule_name: r for r in session.scalars(select(BusinessRule))}


@pytest.fixture(scope="module")
def section_3(retriever):
    active = [
        e for e in retriever.items
        if e.doc_id == "refund-policy" and e.section_id == "3" and e.is_active_on(SANDBOX_TODAY)
    ]
    assert len(active) == 1
    return active[0].text


@pytest.mark.parametrize("order_id, eligible, reason, sections", SCENARIOS, ids=ORDER_IDS)
def test_check_return_policy_matches_expectation(session, order_id, eligible, reason, sections):
    result = check_return_policy(session, order_id)
    assert result["eligible"] is eligible
    expected_codes = {
        "ORD-1001": None, "ORD-1005": None, "ORD-1006": "outside_return_window",
        "ORD-1002": "outside_return_window", "ORD-1003": "status_not_eligible",
        "ORD-1004": "status_not_eligible", "ORD-1007": "no_returnable_items",
    }
    assert result["reason_code"] == expected_codes[order_id]


@pytest.mark.parametrize("order_id, eligible, reason, sections", REJECTED, ids=[s[0] for s in REJECTED])
def test_rejection_reason_maps_to_matching_policy_section(retriever, order_id, eligible, reason, sections):
    code = {
        "ORD-1006": "outside_return_window", "ORD-1002": "outside_return_window",
        "ORD-1003": "status_not_eligible", "ORD-1004": "status_not_eligible",
        "ORD-1007": "no_returnable_items",
    }[order_id]
    evidence_id = evidence_id_for(code)
    assert evidence_id in sections
    assert evidence_id in retriever.eligible_ids(SANDBOX_TODAY, "default")


@pytest.mark.parametrize("order_id, eligible, reason, sections", ACCEPTED, ids=[s[0] for s in ACCEPTED])
def test_eligible_reason_retrieves_matching_policy_section(retriever, order_id, eligible, reason, sections):
    found = retriever.retrieve(reason, SANDBOX_TODAY, k=3, mode="hybrid")
    assert sections & {e.evidence_id for e in found}


@pytest.mark.parametrize("order_id, eligible, reason, sections", SCENARIOS, ids=ORDER_IDS)
def test_retrieval_uses_current_policy_version(retriever, order_id, eligible, reason, sections):
    found = retriever.retrieve(reason, SANDBOX_TODAY, k=5, mode="hybrid")
    assert not any(e.version == "1.0" for e in found if e.doc_id == "refund-policy")


def test_sandbox_day_uses_current_policy(retriever):
    allowed = retriever.eligible_ids(SANDBOX_TODAY, "default")
    refund_ids = {e.evidence_id for e in retriever.items if e.doc_id == "refund-policy"}
    assert {i for i in allowed if i in refund_ids} == {
        i for i in refund_ids if i.startswith("refund-policy:2.0:")
    }


def test_return_window_days_matches_policy(rules, section_3):
    assert f"{rules['return_window_days'].value} calendar days" in section_3


def test_return_window_start_matches_policy(rules, section_3):
    assert f"`{rules['return_window_start'].value}`" in section_3


def test_policy_names_the_rules_it_depends_on(section_3):
    for name in ("return_window_days", "return_window_start"):
        assert name in section_3


def test_rules_are_in_force_on_sandbox_date(rules):
    for rule in rules.values():
        assert rule.effective_from <= SANDBOX_TODAY
        assert rule.effective_to is None or rule.effective_to >= SANDBOX_TODAY


def test_record_tables_match_domain_models():
    tables = set(Base.metadata.tables)
    assert tables <= RECORD_TABLES
    assert RECORD_TABLES - tables == PLANNED_TABLES


def test_every_domain_reason_code_is_mapped_or_explicitly_has_no_policy():
    assert emitted_reason_codes() <= set(REASON_SECTIONS) | set(NO_POLICY)


def test_reason_code_policy_sections_are_valid(retriever):
    eligible = retriever.eligible_ids(SANDBOX_TODAY, "default")
    for code in REASON_SECTIONS:
        evidence_id = evidence_id_for(code)
        if evidence_id.startswith("refund-policy:"):
            assert evidence_id in eligible, code


def test_record_sources_are_classified_as_records():
    from knowledge.adapters import classify_source
    assert classify_source("quotes:Q-1") is FactSource.RECORD


def test_rejected_order_flows_from_domain_to_packet(session, retriever):
    result = check_return_policy(session, "ORD-1006")
    assert result["eligible"] is False

    evidence_id = evidence_id_for(result["reason_code"])
    section = next(e for e in retriever.items if e.evidence_id == evidence_id)

    ledger = FactLedger(evidence_exists=lambda ref: any(e.evidence_id == ref for e in retriever.items))
    order_fact = FactRecord(
        fact_id="order:ORD-1006", tenant_id="default", claim=result["reason"],
        source_type=FactSource.RECORD, source_ref="orders:ORD-1006", confidence=1.0,
    )
    policy_fact, valid_until = fact_from_evidence(
        section, "The return window starts on the delivery date", depends_on=["order:ORD-1006"],
    )
    ledger.add(order_fact)
    ledger.add(policy_fact, valid_until=valid_until)

    packet = build_packet(ledger, Role.SUPPORT, constraints=["customer asked about a late return"])
    assert {f.source_ref for f in packet.facts} == {"orders:ORD-1006", evidence_id}
    assert packet.evidence_ids == (evidence_id,)
