import math

from knowledge.lexical import tokenize

MIN_COVERAGE = 0.30
MIN_PREFIX = 4


def terms_match(query_term, section_term):
    if query_term == section_term:
        return True
    shorter = min(len(query_term), len(section_term))
    return shorter >= MIN_PREFIX and (
        section_term.startswith(query_term) or query_term.startswith(section_term)
    )


class CoverageGate:
    def __init__(self, items, idf, min_coverage=MIN_COVERAGE):
        self.min_coverage = min_coverage
        self.idf = idf
        self.default_idf = math.log(1 + (len(items) + 0.5) / 0.5)
        self.section_terms = {
            item.evidence_id: set(tokenize(f"{item.metadata.get('title', '')} {item.text}"))
            for item in items
        }

    def weight(self, term):
        return self.idf.get(term, self.default_idf)

    def coverage(self, query_terms, evidence_id):
        total = sum(self.weight(t) for t in query_terms)
        if total == 0:
            return 0.0
        section_terms = self.section_terms[evidence_id]
        matched = sum(
            self.weight(t) for t in query_terms if any(terms_match(t, s) for s in section_terms)
        )
        return matched / total

    def best_coverage(self, query, allowed):
        query_terms = set(tokenize(query))
        if not query_terms or not allowed:
            return 0.0
        return max(self.coverage(query_terms, evidence_id) for evidence_id in allowed)

    def passes(self, query, allowed):
        if self.min_coverage <= 0:
            return True
        return self.best_coverage(query, allowed) >= self.min_coverage
