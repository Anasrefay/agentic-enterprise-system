from functools import lru_cache

from knowledge.evidence import DEFAULT_TENANT_ID, Authority
from knowledge.lexical import Bm25Index
from knowledge.parser import load_corpus

AUTHORITY_WEIGHTS = {Authority.SUMMARY: 0.3}


class Retriever:
    def __init__(self, items=None):
        self.items = list(items) if items is not None else load_corpus()
        self.index = Bm25Index(self.items)

    def eligible_ids(self, as_of, tenant_id):
        tenants = {tenant_id, DEFAULT_TENANT_ID}
        active = [
            e for e in self.items if e.tenant_id in tenants and e.is_active_on(as_of)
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
            if (e.effective_from, e.version) == newest[(e.doc_id, e.tenant_id)]
        }

    def retrieve(self, query, as_of, tenant_id=DEFAULT_TENANT_ID, k=5):
        if k <= 0:
            return []
        allowed = self.eligible_ids(as_of, tenant_id)
        results = self.index.search(query, k=len(self.items), allowed=allowed)
        weighted = [
            (score * AUTHORITY_WEIGHTS.get(e.authority, 1.0), e) for e, score in results
        ]
        weighted.sort(key=lambda pair: (-pair[0], pair[1].evidence_id))
        return [e for _, e in weighted[:k]]


@lru_cache(maxsize=1)
def default_retriever():
    return Retriever()


def retrieve(query, as_of, tenant_id=DEFAULT_TENANT_ID, k=5):
    return default_retriever().retrieve(query, as_of, tenant_id, k)