
import re

from knowledge.lexical import tokenize


def _normalise_phrase(text):
    return re.sub(r"\s+", " ", text.lower()).strip()


def is_answerable(query, evidence):
    """
    Check whether one coverage description supports the query.

    A result is accepted when:
    - A specific coverage phrase appears in the query, or
    - At least two meaningful query terms match one coverage phrase.

    If coverage is missing, use the evidence title and text as a fallback.
    """
    query_text = _normalise_phrase(query)

    coverage = evidence.metadata.get("coverage", [])

    if not coverage:
        coverage = [
            f"{evidence.metadata.get('title', '')} {evidence.text}"
        ]

    query_terms = set(tokenize(query))

    if not query_terms:
        return False

    for phrase in coverage:
        phrase_text = _normalise_phrase(phrase)

        if phrase_text and phrase_text in query_text:
            return True

        phrase_terms = set(tokenize(phrase_text))
        overlap = query_terms & phrase_terms

        if len(overlap) >= 2:
            return True

    return False


def filter_answerable(query, results):
    """
    Keep only evidence with explicit coverage support.
    """
    return [
        (evidence, score)
        for evidence, score in results
        if is_answerable(query, evidence)
    ]
