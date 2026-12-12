from pathlib import Path

import pytest
import yaml

from knowledge.coverage import MIN_COVERAGE, terms_match
from knowledge.dense import HashingEmbedder
from knowledge.retrieve import MODES, Retriever

KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
GOLD = yaml.safe_load((KNOWLEDGE / "gold_queries.yaml").read_text(encoding="utf-8"))["queries"]
HOLDOUT = yaml.safe_load((KNOWLEDGE / "holdout_queries.yaml").read_text(encoding="utf-8"))["queries"]
KNOWN_UNGATED_GOLD = {"q20"}


@pytest.fixture(scope="module")
def retriever():
    return Retriever(embedder=HashingEmbedder())


def run(retriever, q, mode, k=3):
    return retriever.retrieve(
        q["query"], q["as_of"], tenant_id=q.get("tenant_id", "default"), k=k, mode=mode
    )


def no_answer(queries):
    return [q for q in queries if q["expected"] is None]


def answerable(queries):
    return [q for q in queries if q["expected"] is not None]


@pytest.mark.parametrize(
    "query_term, section_term, expected",
    [
        ("refund", "refund", True),
        ("status", "statuse", True),
        ("ship", "shipping", True),
        ("day", "dayz", False),
        ("order", "border", False),
        ("tax", "taxi", False),
    ],
)
def test_terms_match(query_term, section_term, expected):
    assert terms_match(query_term, section_term) is expected


def test_default_cutoff_is_used(retriever):
    assert retriever.gate.min_coverage == MIN_COVERAGE


def test_query_with_only_stop_words_has_no_coverage(retriever):
    allowed = retriever.eligible_ids(GOLD[0]["as_of"], "default")
    assert retriever.gate.best_coverage("what is the", allowed) == 0.0


def test_unknown_words_have_no_coverage(retriever):
    allowed = retriever.eligible_ids(GOLD[0]["as_of"], "default")
    assert retriever.gate.best_coverage("gift wrapping", allowed) == 0.0


def test_gate_can_be_switched_off():
    open_retriever = Retriever(embedder=HashingEmbedder(), min_coverage=0)
    q = next(q for q in GOLD if q["id"] == "q49")
    assert run(open_retriever, q, "lexical")


@pytest.mark.parametrize("mode", MODES)
def test_gold_no_answer_queries_are_empty(retriever, mode):
    for q in no_answer(GOLD):
        if q["id"] not in KNOWN_UNGATED_GOLD:
            assert run(retriever, q, mode) == [], q["id"]


@pytest.mark.parametrize("mode", MODES)
def test_known_ungated_gold_queries_still_return_results(retriever, mode):
    for q in no_answer(GOLD):
        if q["id"] in KNOWN_UNGATED_GOLD:
            assert run(retriever, q, mode), q["id"]


@pytest.mark.parametrize("mode", MODES)
def test_gold_answerable_queries_are_never_gated(retriever, mode):
    for q in answerable(GOLD):
        assert run(retriever, q, mode), q["id"]


@pytest.mark.parametrize("mode", MODES)
def test_gate_does_not_change_ranking_of_passing_queries(retriever, mode):
    open_retriever = Retriever(embedder=HashingEmbedder(), min_coverage=0)
    for q in answerable(GOLD):
        gated = [e.evidence_id for e in run(retriever, q, mode, k=5)]
        ungated = [e.evidence_id for e in run(open_retriever, q, mode, k=5)]
        assert gated == ungated, q["id"]


@pytest.mark.parametrize("mode", MODES)
def test_holdout_no_answer_queries_are_mostly_empty(retriever, mode):
    queries = no_answer(HOLDOUT)
    empty = sum(1 for q in queries if not run(retriever, q, mode))
    assert len(queries) == 10
    assert empty >= 8


@pytest.mark.parametrize("mode", MODES)
def test_holdout_answerable_losses_are_bounded(retriever, mode):
    queries = answerable(HOLDOUT)
    lost = sum(1 for q in queries if not run(retriever, q, mode))
    assert len(queries) == 8
    assert lost <= 2
