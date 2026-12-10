import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select
from sqlalchemy.orm import Session

from domain.db import SANDBOX_TODAY, make_engine
from domain.models import BusinessRule
from domain.seed import reset_and_seed
from domain.tools import check_return_policy
from knowledge.dense import HashingEmbedder
from knowledge.reason_codes import evidence_id_for_message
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


@pytest.fixture(scope="module")
def session():
    engine = make_engine()
    reset_and_seed(engine)
    with Session(engine) as db:
        yield db


@pytest.fixture(scope="module")
def retriever():
    return Retriever(embedder=HashingEmbedder())


@pytest.mark.parametrize("order_id, eligible, reason, sections", SCENARIOS, ids=ORDER_IDS)
def test_check_return_policy_matches_expectation(session, order_id, eligible, reason, sections):
    result = check_return_policy(session, order_id)
    assert result["eligible"] is eligible
    assert result["reason"] == reason


REJECTED = [s for s in SCENARIOS if not s[1]]
ACCEPTED = [s for s in SCENARIOS if s[1]]


@pytest.mark.parametrize("order_id, eligible, reason, sections", REJECTED, ids=[s[0] for s in REJECTED])
def test_rejection_reason_maps_to_matching_policy_section(retriever, order_id, eligible, reason, sections):
    evidence_id = evidence_id_for_message(reason)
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


def test_business_rules_match_policy_text(session, retriever):
    text = {e.evidence_id: e.text for e in retriever.items}["refund-policy:2.0:3"]
    rules = {rule.rule_name: rule.value for rule in session.scalars(select(BusinessRule))}
    assert f"{rules['return_window_days']} calendar days" in text
    assert f"`{rules['return_window_start']}`" in text


def test_sandbox_day_uses_current_policy(retriever):
    allowed = retriever.eligible_ids(SANDBOX_TODAY, "default")
    refund_ids = {e.evidence_id for e in retriever.items if e.doc_id == "refund-policy"}
    assert {i for i in allowed if i in refund_ids} == {
        i for i in refund_ids if i.startswith("refund-policy:2.0:")
    }