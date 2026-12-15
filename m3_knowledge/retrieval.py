"""M3 - Policy retrieval: parse the corpus, search it, return typed evidence.

    retrieve(query, tenant_id, as_of) -> list[Evidence]

Guarantees (checked by tests):
  * only evidence for the caller's tenant (or the shared "default" tenant),
  * only the newest version that is active on `as_of` (superseded/expired
    policies are never returned),
  * if the query is not covered by any section, nothing is returned
    (better to say "no policy found" than to cite an unrelated section).

Search = BM25 (lexical). `mode="hybrid"` also adds sentence-transformer
embeddings with reciprocal-rank fusion when that package is installed.
Retrieved text is DATA: agents may quote it, but it can never trigger tools
or approvals (M5 enforces this in code).
"""

import math
import re
import warnings
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
SHARED_TENANT = "default"
MIN_COVERAGE = 0.30  # share of query term weight that must appear in a section
STOP_WORDS = set(
    "a an and are as at be by can do does for from has have how i if in is it its of on or "
    "that the their this to was what when which who will with you your".split()
)


class Evidence(BaseModel):
    evidence_id: str  # "<doc_id>:<version>:<section>", e.g. "refund-policy:2.0:3"
    doc_id: str
    version: str
    section_id: str
    title: str
    text: str
    tenant_id: str
    authority: str  # official | guideline | summary
    effective_from: date
    effective_to: date | None = None

    def is_active_on(self, day: date) -> bool:
        return self.effective_from <= day and (self.effective_to is None or day <= self.effective_to)


# ---------------------------------------------------------------- parsing
def parse_document(path: Path) -> list[Evidence]:
    """Split one markdown policy into one Evidence per '## N. Title' section."""
    text = path.read_text(encoding="utf-8")
    front = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if front is None:
        raise ValueError(f"{path.name}: front matter is missing")
    meta = yaml.safe_load(front.group(1))
    body = text[front.end():]
    headings = list(re.finditer(r"^## (\d+)\.[ \t]*(.+)$", body, re.M))
    sections = []
    for i, h in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
        version = str(meta["version"])
        sections.append(Evidence(
            evidence_id=f"{meta['doc_id']}:{version}:{h.group(1)}", doc_id=meta["doc_id"],
            version=version, section_id=h.group(1), title=h.group(2).strip(),
            text=body[h.end():end].strip(), tenant_id=meta.get("tenant_id") or SHARED_TENANT,
            authority=meta["authority"], effective_from=meta["effective_from"],
            effective_to=meta.get("effective_to"),
        ))
    return sections


def load_corpus(directory: Path = CORPUS_DIR) -> list[Evidence]:
    return [e for path in sorted(directory.glob("*.md")) for e in parse_document(path)]


# ---------------------------------------------------------------- BM25
def tokenize(text: str) -> list[str]:
    tokens = []
    for t in re.findall(r"[a-z0-9]+", text.lower()):
        if t in STOP_WORDS:
            continue
        for suffix, min_len in (("ing", 6), ("ed", 5), ("s", 4)):  # tiny stemmer
            if len(t) >= min_len and t.endswith(suffix) and not t.endswith("ss"):
                t = t[: -len(suffix)]
                break
        tokens.append(t)
    return tokens


class Retriever:
    def __init__(self, items: list[Evidence] | None = None, k1: float = 1.5, b: float = 0.75):
        self.items = items if items is not None else load_corpus()
        self.k1, self.b = k1, b
        self.counts = [Counter(tokenize(f"{e.title} {e.text}")) for e in self.items]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.avg_len = sum(self.lengths) / max(len(self.lengths), 1)
        df = Counter(term for c in self.counts for term in c)
        n = len(self.items)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.unknown_idf = math.log(1 + (n + 0.5) / 0.5)
        self._embeddings = None

    def eligible(self, tenant_id: str, as_of: date) -> set[int]:
        """Indexes of sections the caller may see: right tenant, active, newest version."""
        active = [i for i, e in enumerate(self.items)
                  if e.tenant_id in (tenant_id, SHARED_TENANT) and e.is_active_on(as_of)]
        newest: dict[tuple, tuple] = {}
        for i in active:
            e = self.items[i]
            key, rank = (e.doc_id, e.tenant_id), (e.effective_from, e.version)
            newest[key] = max(newest.get(key, rank), rank)
        return {i for i in active
                if (self.items[i].effective_from, self.items[i].version)
                == newest[(self.items[i].doc_id, self.items[i].tenant_id)]}

    def _covered(self, terms: set[str], allowed: set[int]) -> bool:
        """Abstain when no section mentions enough of the query (prefix match >= 4 chars)."""
        weight = lambda t: self.idf.get(t, self.unknown_idf)
        total = sum(weight(t) for t in terms)
        if total == 0:
            return False

        def matches(q: str, s: str) -> bool:
            return q == s or (min(len(q), len(s)) >= 4 and (q.startswith(s) or s.startswith(q)))

        best = max((sum(weight(t) for t in terms if any(matches(t, s) for s in self.counts[i]))
                    for i in allowed), default=0.0)
        return best / total >= MIN_COVERAGE

    def _bm25(self, terms: list[str], allowed: set[int]) -> list[tuple[int, float]]:
        scores = []
        for i in allowed:
            score = 0.0
            for t in terms:
                tf = self.counts[i].get(t, 0)
                if tf:
                    norm = tf + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_len)
                    score += self.idf[t] * tf * (self.k1 + 1) / norm
            if score > 0:
                if self.items[i].authority == "summary":  # summaries rank below official text
                    score *= 0.3
                scores.append((i, score))
        return sorted(scores, key=lambda p: (-p[1], self.items[p[0]].evidence_id))

    def _dense(self, query: str, allowed: set[int]) -> list[tuple[int, float]]:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            warnings.warn("sentence-transformers not installed: hybrid falls back to lexical")
            return []
        if self._embeddings is None:
            self._model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
            texts = [f"{e.title}. {e.text}" for e in self.items]
            self._embeddings = self._model.encode(texts, normalize_embeddings=True)
        q = self._model.encode([query], normalize_embeddings=True)[0]
        scores = [(i, float(self._embeddings[i] @ q)) for i in allowed]
        return sorted([p for p in scores if p[1] > 0.2], key=lambda p: -p[1])

    def retrieve(self, query: str, tenant_id: str, as_of: date, k: int = 3,
                 mode: str = "lexical") -> list[Evidence]:
        allowed = self.eligible(tenant_id, as_of)
        terms = tokenize(query)
        if not allowed or not self._covered(set(terms), allowed):
            return []
        ranked = self._bm25(terms, allowed)
        if mode == "hybrid":  # reciprocal rank fusion of lexical + dense rankings
            fused: dict[int, float] = {}
            for ranking in (ranked, self._dense(query, allowed)):
                for pos, (i, _) in enumerate(ranking, start=1):
                    fused[i] = fused.get(i, 0.0) + 1 / (60 + pos)
            ranked = sorted(fused.items(), key=lambda p: -p[1])
        return [self.items[i] for i, _ in ranked[:k]]


@lru_cache(maxsize=1)
def default_retriever() -> Retriever:
    return Retriever()


def retrieve(query: str, tenant_id: str, as_of: date, k: int = 3, mode: str = "lexical"):
    return default_retriever().retrieve(query, tenant_id, as_of, k, mode)


def evidence_exists(evidence_id: str) -> bool:
    return any(e.evidence_id == evidence_id for e in default_retriever().items)
