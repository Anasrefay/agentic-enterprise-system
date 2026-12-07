from datetime import date

import pytest

from knowledge.dense import DenseIndex, HashingEmbedder
from knowledge.retrieve import Retriever, reciprocal_rank_fusion

DAY = date(2026, 3, 1)


@pytest.fixture(scope="module")
def retriever():
    return Retriever(embedder=HashingEmbedder())


def test_hashing_embedder_is_deterministic_and_normalized():
    embedder = HashingEmbedder()
    first = embedder.embed(["refund window"])
    second = embedder.embed(["refund window"])
    assert (first == second).all()
    assert abs(float((first[0] ** 2).sum()) - 1.0) < 1e-5


def test_dense_index_respects_allowed_ids(retriever):
    item = retriever.items[0]
    index = DenseIndex(retriever.items, HashingEmbedder())
    results = index.search("refund", k=10, allowed={item.evidence_id}, min_score=-1.0)
    assert [e.evidence_id for e, _ in results] == [item.evidence_id]


def test_rrf_rewards_items_ranked_high_in_both_lists(retriever):
    a, b, c = retriever.items[:3]
    fused = reciprocal_rank_fusion([[(a, 1), (b, 1)], [(a, 1), (c, 1)]])
    ranked = sorted(fused, key=lambda pair: -pair[1])
    assert ranked[0][0] is a


@pytest.mark.parametrize("mode", ["lexical", "dense", "hybrid"])
def test_every_mode_returns_only_eligible_evidence(retriever, mode):
    allowed = retriever.eligible_ids(date(2025, 6, 1), "default")
    found = retriever.retrieve("How many days to return an item?", date(2025, 6, 1), mode=mode)
    assert found
    assert all(e.evidence_id in allowed for e in found)
    assert all(e.version == "1.0" for e in found if e.doc_id == "refund-policy")


@pytest.mark.parametrize("mode", ["lexical", "dense", "hybrid"])
def test_every_mode_respects_k(retriever, mode):
    assert len(retriever.retrieve("refund", DAY, k=2, mode=mode)) <= 2
    assert retriever.retrieve("refund", DAY, k=0, mode=mode) == []


def test_hybrid_finds_refund_window(retriever):
    found = retriever.retrieve("What is the return window?", DAY, k=3, mode="hybrid")
    assert ("refund-policy", "2.0", "3") in [(e.doc_id, e.version, e.section_id) for e in found]


def test_unknown_mode_is_rejected(retriever):
    with pytest.raises(ValueError):
        retriever.retrieve("refund", DAY, mode="fuzzy")