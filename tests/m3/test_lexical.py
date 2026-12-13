from types import SimpleNamespace

import pytest

from knowledge.lexical import Bm25Index, stem, tokenize


def item(evidence_id, title, text):
    return SimpleNamespace(evidence_id=evidence_id, text=text, metadata={"title": title})


ITEMS = [
    item("a:1:1", "Return window", "The return window is a number of days."),
    item("a:1:2", "Shipped orders", "A shipped order cannot be cancelled."),
    item("b:1:1", "Refund amount", "The refund is the unit price times the quantity."),
]


def ids(results):
    return [found.evidence_id for found, _ in results]


def test_tokenize_lowercases_and_drops_stop_words():
    assert tokenize("The Return Window") == ["return", "window"]


def test_tokenize_splits_underscore_names():
    assert tokenize("return_window_days") == ["return", "window", "day"]


@pytest.mark.parametrize(
    "word, expected",
    [
        ("cancelled", "cancel"),
        ("cancel", "cancel"),
        ("shipped", "ship"),
        ("shipping", "ship"),
        ("ship", "ship"),
        ("refunded", "refund"),
        ("refunds", "refund"),
        ("orders", "order"),
        ("glass", "glass"),
    ],
)
def test_stem(word, expected):
    assert stem(word) == expected


def test_search_ranks_best_match_first():
    assert ids(Bm25Index(ITEMS).search("how long is the return window"))[0] == "a:1:1"


def test_title_words_are_searchable():
    items = [item("t:1:1", "Return window", "Nothing relevant here.")]
    assert ids(Bm25Index(items).search("window")) == ["t:1:1"]


def test_rare_word_outweighs_common_word():
    items = [
        item("x:1:1", "", "refund order status"),
        item("x:1:2", "", "refund order shipped"),
        item("x:1:3", "", "refund order window"),
    ]
    assert ids(Bm25Index(items).search("order window"))[0] == "x:1:3"


def test_allowed_limits_results():
    results = Bm25Index(ITEMS).search("return window order", allowed={"a:1:2"})
    assert ids(results) == ["a:1:2"]


def test_no_match_returns_empty():
    assert Bm25Index(ITEMS).search("lost packages") == []


def test_empty_query_returns_empty():
    assert Bm25Index(ITEMS).search("") == []


def test_k_limits_results():
    items = [item(f"x:1:{n}", "", "refund order") for n in range(3)]
    assert len(Bm25Index(items).search("refund", k=2)) == 2


def test_ties_are_sorted_by_evidence_id():
    items = [item("b:1:1", "", "refund order"), item("a:1:1", "", "refund order")]
    assert ids(Bm25Index(items).search("refund")) == ["a:1:1", "b:1:1"]


def test_scores_are_positive_and_descending():
    scores = [score for _, score in Bm25Index(ITEMS).search("order return window")]
    assert scores
    assert all(score > 0 for score in scores)
    assert scores == sorted(scores, reverse=True)


def test_empty_index_returns_empty():
    assert Bm25Index([]).search("refund") == []
