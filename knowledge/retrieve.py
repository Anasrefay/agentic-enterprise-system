
from functools import lru_cache

from knowledge.answerability import filter_answerable
from knowledge.dense import DenseIndex
from knowledge.evidence import DEFAULT_TENANT_ID, Authority
from knowledge.lexical import Bm25Index
from knowledge.parser import load_corpus

AUTHORITY_WEIGHTS = {Authority.SUMMARY: 0.3}
RRF_K = 60
MODES = ("lexical", "dense", "hybrid")


def reciprocal_rank_fusion(rankings, k=RRF_K):
    fused = {}

    for ranking in rankings:
        for position, (item, _score) in enumerate(ranking, start=1):
            entry = fused.setdefault(item.evidence_id, [0.0, item])
            entry[0] += 1.0 / (k + position)

    return [(entry[1], entry[0]) for entry in fused.values()]


class Retriever:
    def __init__(self, items=None, embedder=None, dense_min_score=0.2):
        self.items = list(items) if items is not None else load_corpus()
        self.index = Bm25Index(self.items)
        self.embedder = embedder
        self.dense_min_score = dense_min_score
        self._dense = None

    @property
    def dense_index(self):
        if self._dense is None:
            self._dense = DenseIndex(self.items, self.embedder)

        return self._dense

    def eligible_ids(self, as_of, tenant_id):
        tenants = {tenant_id, DEFAULT_TENANT_ID}

        active = [
            e for e in self.items
            if e.tenant_id in tenants and e.is_active_on(as_of)
        ]

        newest = {}

        for e in active:
            group = (e.doc_id, e.tenant_id)
            rank = (e.effective_from, e.version)

            if group not in newest or rank > newest[group]:
                newest[group] = rank

        return {
            e.evidence_id
            for e in active
            if (e.effective_from, e.version)
            == newest[(e.doc_id, e.tenant_id)]
        }

    def _ranked(self, query, allowed, mode):
        size = len(self.items)

        if mode == "lexical":
            return self.index.search(
                query, k=size, allowed=allowed
            )

        if mode == "dense":
            return self.dense_index.search(
                query,
                k=size,
                allowed=allowed,
                min_score=self.dense_min_score,
            )

        lexical = self.index.search(
            query, k=size, allowed=allowed
        )

        dense = self.dense_index.search(
            query,
            k=size,
            allowed=allowed,
            min_score=self.dense_min_score,
        )

        return reciprocal_rank_fusion([lexical, dense])

    def retrieve(
        self,
        query,
        as_of,
        tenant_id=DEFAULT_TENANT_ID,
        k=5,
        mode="lexical",
    ):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")

        if k <= 0:
            return []

        allowed = self.eligible_ids(as_of, tenant_id)

        results = self._ranked(query, allowed, mode)

        results = filter_answerable(query, results)

        weighted = [
            (
                score * AUTHORITY_WEIGHTS.get(e.authority, 1.0),
                e,
            )
            for e, score in results
        ]

        weighted.sort(
            key=lambda pair: (-pair[0], pair[1].evidence_id)
        )

        return [e for _, e in weighted[:k]]


@lru_cache(maxsize=1)
def default_retriever():
    return Retriever()


def retrieve(
    query,
    as_of,
    tenant_id=DEFAULT_TENANT_ID,
    k=5,
    mode="lexical",
):
    return default_retriever().retrieve(
        query, as_of, tenant_id, k, mode
    )
