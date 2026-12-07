import hashlib
import re
import warnings

import numpy as np

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
WORD = re.compile(r"[a-z0-9]+")


class HashingEmbedder:
    name = "hashing-char-ngrams"

    def __init__(self, dim=1024, ngram_sizes=(3, 4)):
        self.dim = dim
        self.ngram_sizes = ngram_sizes

    def _features(self, text):
        for word in WORD.findall(text.lower()):
            padded = f" {word} "
            yield "w:" + word
            for n in self.ngram_sizes:
                for i in range(len(padded) - n + 1):
                    yield padded[i : i + n]

    def embed(self, texts):
        matrix = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for feature in self._features(text):
                digest = hashlib.md5(feature.encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "little") % self.dim
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                matrix[row, index] += sign
        return _normalize(matrix)


class SentenceTransformerEmbedder:
    def __init__(self, model_name=DEFAULT_MODEL):
        from sentence_transformers import SentenceTransformer

        self.name = model_name
        self.model = SentenceTransformer(model_name)

    def embed(self, texts):
        vectors = self.model.encode(list(texts), normalize_embeddings=True)
        return np.asarray(vectors, dtype=np.float32)


def _normalize(matrix):
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def default_embedder():
    try:
        return SentenceTransformerEmbedder()
    except Exception as error:
        warnings.warn(f"sentence-transformers unavailable ({error}); using the hashing embedder")
        return HashingEmbedder()


class DenseIndex:
    def __init__(self, items, embedder=None):
        self.items = list(items)
        self.embedder = embedder if embedder is not None else default_embedder()
        texts = [self._text(item) for item in self.items]
        if texts:
            self.vectors = self.embedder.embed(texts)
        else:
            self.vectors = np.zeros((0, 1), dtype=np.float32)

    @staticmethod
    def _text(item):
        return f"{item.metadata.get('title', '')}. {item.text}"

    def search(self, query, k=5, allowed=None, min_score=0.0):
        if not self.items:
            return []
        query_vector = self.embedder.embed([query])[0]
        scores = self.vectors @ query_vector
        scored = []
        for index, item in enumerate(self.items):
            if allowed is not None and item.evidence_id not in allowed:
                continue
            score = float(scores[index])
            if score > min_score:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1].evidence_id))
        return [(item, score) for score, item in scored[:k]]