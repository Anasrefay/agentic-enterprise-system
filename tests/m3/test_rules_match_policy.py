import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select
from sqlalchemy.orm import Session

from domain.db import SANDBOX_TODAY, make_engine
from domain.models import BusinessRule
from domain.seed import reset_and_seed
from knowledge.dense import HashingEmbedder
from knowledge.retrieve import Retriever


@pytest.fixture(scope="module")
def rules():
    engine = make_engine()
    reset_and_seed(engine)
    with Session(engine) as db:
        return {r.rule_name: r for r in db.scalars(select(BusinessRule))}


@pytest.fixture(scope="module")
def section_3():
    items = Retriever(embedder=HashingEmbedder()).items
    active = [e for e in items if e.doc_id == "refund-policy" and e.section_id == "3"
              and e.is_active_on(SANDBOX_TODAY)]
    assert len(active) == 1
    return active[0].text


def test_return_window_days_matches_policy(rules, section_3):
    assert f"{rules['return_window_days'].value} calendar days" in section_3


def test_return_window_start_matches_policy(rules, section_3):
    assert f"`{rules['return_window_start'].value}`" in section_3


def test_policy_names_the_rules_it_depends_on(rules, section_3):
    for name in ("return_window_days", "return_window_start"):
        assert name in section_3


def test_rules_are_in_force_on_sandbox_date(rules):
    for rule in rules.values():
        assert rule.effective_from <= SANDBOX_TODAY
        assert rule.effective_to is None or rule.effective_to >= SANDBOX_TODAY