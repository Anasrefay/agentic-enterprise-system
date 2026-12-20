"""M3: retrieval is tenant-scoped, version-aware and grounded; the ledger keeps truth."""
from datetime import date
from pathlib import Path

import pytest
import yaml

from common.contracts import Fact
from m3_knowledge.ledger import FactLedger, LedgerError
from m3_knowledge.retrieval import retrieve

TODAY = date(2026, 11, 30)


def ids(query, tenant="T1", day=TODAY, k=3):
    return [e.evidence_id for e in retrieve(query, tenant, day, k=k)]


def test_returns_active_version_only():
    found = ids("How many days does a customer have to return an item?")
    assert "refund-policy:2.0:3" in found
    assert not any(i.startswith("refund-policy:1.0") for i in found)


def test_tenant_isolation():
    assert any(i.startswith("pickup-policy") for i in ids("collect my order from the shop", "T1"))
    assert not any(i.startswith("pickup-policy") for i in ids("collect my order from the shop", "T2"))


def test_abstains_when_nothing_relevant():
    assert ids("What is the office wifi password?") == []


def test_gold_query_recall_at_3():
    path = Path(__file__).resolve().parent.parent / "m3_knowledge" / "gold_queries.yaml"
    queries = [q for q in yaml.safe_load(path.read_text())["queries"] if q["expected"]]
    hits = 0
    for q in queries:
        wanted = [q["expected"]] + q.get("also_acceptable", [])
        found = ids(q["query"], q.get("tenant_id", "default"), q["as_of"])
        hits += any(f"{w['doc_id']}:{w['version']}:{w['section_id']}" in found for w in wanted)
    assert hits / len(queries) >= 0.80  # measured baseline; raise it when retrieval improves


def test_changed_fact_invalidates_dependents():
    ledger = FactLedger()
    ledger.record(Fact(key="request.quantity", value=2, source="request"))
    ledger.record(Fact(key="quote.total_amount", value="1900.00", source="products:P-2"),
                  depends_on=["request.quantity"])
    invalidated = ledger.record(Fact(key="request.quantity", value=3, source="request"))
    assert invalidated == ["quote.total_amount"]
    assert ledger.get("quote.total_amount") is None and ledger.get("request.quantity") == 3


def test_generated_text_cannot_overwrite_records():
    ledger = FactLedger()
    ledger.record(Fact(key="order.status", value="delivered", source="orders:ORD-1001"))
    with pytest.raises(LedgerError):
        ledger.record(Fact(key="order.status", value="refunded", source="llm", authoritative=False))


def test_role_packets_are_selective():
    ledger = FactLedger()
    ledger.record(Fact(key="order.status", value="delivered", source="orders:ORD-1001"))
    ledger.record(Fact(key="stock.available", value=4, source="inventory:P-2"))
    assert "stock.available" not in ledger.packet("finance")
    assert "order.status" in ledger.packet("finance")


def test_restock_policy_sections_are_retrieved():
    coverage = ids("How many coverage days should the stock cover in a restock plan?", "default")
    deferred = ids("What happens to restock plan lines that go over the spending limit?", "default")
    assert "replenishment-policy:1.0:7" in coverage
    assert "replenishment-policy:1.0:8" in deferred


def test_plan_facts_reach_only_the_roles_that_need_them():
    ledger = FactLedger()
    ledger.record(Fact(key="plan.total_cost", value="1250.00", source="restock_plan"))
    ledger.record(Fact(key="plan.deferred_lines", value=1, source="restock_plan"))
    for role in ("operations", "finance"):
        assert {"plan.total_cost", "plan.deferred_lines"} <= set(ledger.packet(role))
    for role in ("support", "sales"):
        assert not any(k.startswith("plan.") for k in ledger.packet(role))
