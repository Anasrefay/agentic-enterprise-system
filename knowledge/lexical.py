import math
import re
from collections import Counter

STOP_WORDS = frozenset(
    "a an and are as at be by can do does for from has have how i if in is it its of on or "
    "that the their this to was what when which who will with you your".split()
)
TOKEN = re.compile(r"[a-z0-9]+")


def stem(token):
    if len(token) > 5 and token.endswith("ing"):
        token = token[:-3]
    elif len(token) > 4 and token.endswith("ed"):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    else:
        return token
    if len(token) > 3 and token[-1] == token[-2] and token[-2:] not in ("ss", "ff", "zz"):
        token = token[:-1]
    return token


def tokenize(text):
    return [stem(t) for t in TOKEN.findall(text.lower()) if t not in STOP_WORDS]


class Bm25Index:
    def __init__(self, items, k1=1.5, b=0.75):
        self.items = list(items)
        self.k1 = k1
        self.b = b
        self.term_counts = [Counter(tokenize(self._text(item))) for item in self.items]
        self.lengths = [sum(counts.values()) for counts in self.term_counts]
        self.avg_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0
        document_frequency = Counter()
        for counts in self.term_counts:
            document_frequency.update(counts.keys())
        n = len(self.items)
        self.idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5))
            for term, df in document_frequency.items()
        }

    @staticmethod
    def _text(item):
        return f"{item.metadata.get('title', '')} {item.text}"

    def search(self, query, k=5, allowed=None):
        terms = tokenize(query)
        scored = []
        for index, item in enumerate(self.items):
            if allowed is not None and item.evidence_id not in allowed:
                continue
            counts = self.term_counts[index]
            length = self.lengths[index]
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                norm = tf + self.k1 * (1 - self.b + self.b * length / self.avg_length)
                score += self.idf[term] * tf * (self.k1 + 1) / norm
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1].evidence_id))
        return [(item, score) for score, item in scored[:k]]