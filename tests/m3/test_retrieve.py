from datetime import date

import pytest
import yaml

from knowledge.dense import HashingEmbedder
from knowledge.evidence import Authority, Evidence
from knowledge.parser import CORPUS_DIR
from knowledge.retrieve import Retriever, default_retriever, retrieve

GOLD_FILE = CORPUS_DIR.parent / "gold_queries.yaml"


def make(doc_id, version, section_id, text, authority=Authority.OFFICIAL,
         start=date(2026, 1, 1), end=None, tenant="default"):
    return Evidence(
        evidence_id=f"{doc_id}:{version}:{section_id}",
        tenant_id=tenant,
        doc_id=doc_id,
        section_id=section_id,
        text=text,
        source=f"{doc_id}.md",
        authority=authority,
        version=version,
        effective_from=start,
        effective_to=end,
        metadata={"title": "Return window"},
    )


OLD = make("policy", "1.0", "1", "The return window is thirty days.",
           start=date(2025, 1, 1), end=date(2025, 12, 31))
NEW = make("policy", "2.0", "1", "The return window is fourteen days.")
FAQ = make("faq", "1.0", "1", "return window return window return window return window",
           authority=Authority.SUMMARY, start=date(2026, 2, 1))
SHIPPING = make("shipping", "1.0", "1", "A shipped order cannot be cancelled.")
TENANT_DOC = make("tenantpolicy", "1.0", "1", "The return window for tenant one.", tenant="T1")
CORPUS = [OLD, NEW, FAQ, SHIPPING, TENANT_DOC]

DAY_2025 = date(2025, 6, 1)
DAY_2026 = date(2026, 3, 1)


def ids(results):
    return [item.evidence_id for item in results]


def test_returns_evidence_objects():
    results = Retriever(CORPUS).retrieve("return window", DAY_2026)
    assert results
    assert all(isinstance(item, Evidence) for item in results)


def test_only_evidence_active_on_the_date_is_returned():
    assert ids(Retriever(CORPUS).retrieve("return window", DAY_2025)) == ["policy:1.0:1"]


def test_end_date_is_inclusive():
    retriever = Retriever(CORPUS)
    assert "policy:1.0:1" in ids(retriever.retrieve("return window", date(2025, 12, 31)))
    assert "policy:1.0:1" not in ids(retriever.retrieve("return window", date(2026, 1, 1)))
    assert "policy:2.0:1" in ids(retriever.retrieve("return window", date(2026, 1, 1)))


def test_supersession_keeps_newest_version():
    overlapping_old = make("policy", "1.0", "1", "The return window is thirty days.",
                           start=date(2025, 1, 1))
    results = Retriever([overlapping_old, NEW]).retrieve("return window", DAY_2026)
    assert ids(results) == ["policy:2.0:1"]


def test_summary_ranks_below_official():
    results = Retriever(CORPUS).retrieve("return window", DAY_2026)
    assert ids(results)[0] == "policy:2.0:1"
    assert "faq:1.0:1" in ids(results)


def test_default_documents_are_shared_with_tenants():
    assert "policy:2.0:1" in ids(Retriever(CORPUS).retrieve("return window", DAY_2026, tenant_id="T1"))


def test_tenant_documents_are_visible_to_their_tenant():
    assert "tenantpolicy:1.0:1" in ids(
        Retriever(CORPUS).retrieve("return window", DAY_2026, tenant_id="T1")
    )


def test_tenant_documents_are_hidden_from_default():
    assert "tenantpolicy:1.0:1" not in ids(Retriever(CORPUS).retrieve("return window", DAY_2026))


def test_tenant_documents_are_hidden_from_other_tenants():
    assert "tenantpolicy:1.0:1" not in ids(
        Retriever(CORPUS).retrieve("return window", DAY_2026, tenant_id="T2")
    )


def test_k_limits_results():
    assert len(Retriever(CORPUS).retrieve("return window", DAY_2026, tenant_id="T1", k=2)) == 2


@pytest.mark.parametrize("k", [0, -1])
def test_non_positive_k_returns_empty(k):
    assert Retriever(CORPUS).retrieve("return window", DAY_2026, k=k) == []


def test_no_match_returns_empty():
    assert Retriever(CORPUS).retrieve("lost packages", DAY_2026) == []


def test_no_answer_queries_return_empty_for_all_modes():
    queries = yaml.safe_load(
        GOLD_FILE.read_text(encoding="utf-8")
    )["queries"]

    no_answer_queries = [
        q for q in queries if q["expected"] is None
    ]

    retriever = Retriever(embedder=HashingEmbedder())
    failures = []

    for q in no_answer_queries:
        for mode in ("lexical", "dense", "hybrid"):
            results = retriever.retrieve(
                q["query"],
                q["as_of"],
                tenant_id=q.get("tenant_id", "default"),
                k=3,
                mode=mode,
            )

            if results:
                found_ids = [item.evidence_id for item in results]
                failures.append(
                    f"{q['id']} | {mode} | {found_ids}"
                )

    assert not failures, (
        "No-answer queries returned irrelevant evidence:\n"
        + "\n".join(failures)
    )



def test_date_before_any_document_returns_empty():
    assert Retriever(CORPUS).retrieve("return window", date(2024, 1, 1)) == []


def test_results_are_deterministic():
    retriever = Retriever(CORPUS)
    first = ids(retriever.retrieve("return window", DAY_2026, tenant_id="T1"))
    assert first == ids(retriever.retrieve("return window", DAY_2026, tenant_id="T1"))


def answerable_queries():
    queries = yaml.safe_load(GOLD_FILE.read_text(encoding="utf-8"))["queries"]
    return [q for q in queries if q["expected"] is not None]


def correct_ids(q):
    return {
        f"{s['doc_id']}:{s['version']}:{s['section_id']}"
        for s in [q["expected"], *q.get("also_acceptable", [])]
    }


def test_gold_recall_floor():
    hits1 = hits3 = 0
    queries = answerable_queries()
    for q in queries:
        ranked = ids(retrieve(q["query"], q["as_of"], tenant_id=q.get("tenant_id", "default"), k=3))
        hits1 += bool(ranked[:1] and ranked[0] in correct_ids(q))
        hits3 += bool(correct_ids(q) & set(ranked))
    assert len(queries) == 46
    assert hits1 >= 27
    assert hits3 >= 37


KNOWN_SUMMARY_FIRST = {"q43"}


def test_summary_documents_are_ranked_first_only_on_known_queries():
    first = set()
    for q in answerable_queries():
        ranked = ids(retrieve(q["query"], q["as_of"], tenant_id=q.get("tenant_id", "default"), k=1))
        if ranked and ranked[0].startswith(("faq-summary", "customer-returns-guide")):
            first.add(q["id"])
    assert first <= KNOWN_SUMMARY_FIRST


def test_faq_is_never_ranked_first_on_gold_queries():
    for q in answerable_queries():
        ranked = ids(retrieve(q["query"], q["as_of"], tenant_id=q.get("tenant_id", "default"), k=1))
        assert not (ranked and ranked[0].startswith("faq-summary")), q["id"]


def test_module_function_matches_retriever():
    q = answerable_queries()[0]
    assert ids(retrieve(q["query"], q["as_of"])) == ids(Retriever().retrieve(q["query"], q["as_of"]))


def test_default_retriever_is_cached():
    assert default_retriever() is default_retriever()


def test_gold_recall_floor_hybrid():
    retriever = Retriever(embedder=HashingEmbedder())
    hits1 = hits3 = 0
    queries = answerable_queries()
    for q in queries:
        ranked = ids(retriever.retrieve(q["query"], q["as_of"], tenant_id=q.get("tenant_id", "default"), k=3, mode="hybrid"))
        hits1 += bool(ranked[:1] and ranked[0] in correct_ids(q))
        hits3 += bool(correct_ids(q) & set(ranked))
    assert hits1 >= 28
    assert hits3 >= 41