"""Decision-time feature extraction for routing supervision.

Only information that exists *before* a configuration is chosen is allowed
here: the request text plus the caller-supplied category and difficulty. Model
identity, policy choice, response text, tokens, latency, cost, evaluation and
the scenario family are all deliberately excluded.

The text-derived fields reuse :func:`routing.query_only_routing.analyze_text`,
so the feature pipeline observes exactly the same signal the production
query-only router can observe at decision time.
"""

from __future__ import annotations

from typing import Any, Iterable

from routing.query_only_routing import analyze_text, is_read_style
from routing.routing_rules import VALID_CATEGORIES as QUERY_VALID_CATEGORIES
from routing.supervision.types import TrainingCase


FEATURE_SCHEMA_VERSION = "routing-supervision-features-v1"

NUMERIC_FEATURES: tuple[str, ...] = (
    "char_length",
    "word_count",
    "line_count",
    "question_count",
    "matched_keyword_count",
)

BOOLEAN_FEATURES: tuple[str, ...] = (
    "read_style",
    "has_question_mark",
)

CATEGORY_VOCAB: tuple[str, ...] = tuple(sorted(QUERY_VALID_CATEGORIES))
DIFFICULTY_VOCAB: tuple[str, ...] = ("easy", "medium", "hard")
RISK_VOCAB: tuple[str, ...] = ("low", "medium", "high", "critical")
INTENT_VOCAB: tuple[str, ...] = ("read", "write")
UNKNOWN_CATEGORY = "__other__"

CATEGORICAL_VOCAB: dict[str, tuple[str, ...]] = {
    "category": CATEGORY_VOCAB + (UNKNOWN_CATEGORY,),
    "difficulty": DIFFICULTY_VOCAB + (UNKNOWN_CATEGORY,),
    "inferred_category": CATEGORY_VOCAB + (UNKNOWN_CATEGORY,),
    "inferred_risk": RISK_VOCAB + (UNKNOWN_CATEGORY,),
    "inferred_intent": INTENT_VOCAB + (UNKNOWN_CATEGORY,),
}

FEATURE_NAMES: tuple[str, ...] = (
    NUMERIC_FEATURES + BOOLEAN_FEATURES + tuple(CATEGORICAL_VOCAB)
)

# Fields that must never enter the feature dictionary. These are either labels,
# identifiers used for grouping, or post-decision deployment metadata.
FORBIDDEN_FEATURE_NAMES: frozenset[str] = frozenset({
    "case_id",
    "task_id",
    "family",
    "split",
    "config_id",
    "model_alias",
    "selected_model",
    "requested_model",
    "resolved_model",
    "method",
    "policy_version",
    "reason",
    "status",
    "response",
    "error",
    "error_type",
    "evaluation",
    "expected_checks",
    "duration_ms",
    "latency_ms",
    "cost_usd",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "timestamp",
    "run_batch_id",
    "source",
    "validated_success",
})


def _one_hot_names(feature: str, values: Iterable[str]) -> tuple[str, ...]:
    return tuple(f"{feature}={value}" for value in values)


def feature_vector_names() -> tuple[str, ...]:
    """Stable ordered names for the encoded feature vector."""
    names: list[str] = list(NUMERIC_FEATURES) + list(BOOLEAN_FEATURES)
    for feature, values in CATEGORICAL_VOCAB.items():
        names.extend(_one_hot_names(feature, values))
    return tuple(names)


def feature_names() -> tuple[str, ...]:
    """Names of the raw (pre-encoding) decision-time features."""
    return FEATURE_NAMES


def _line_count(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def extract_state_features(case: TrainingCase) -> dict[str, Any]:
    """Extract only decision-time state features from ``case``.

    Raises:
        ValueError: if the case category is not part of the routing domain.
    """
    if case.category not in CATEGORY_VOCAB:
        raise ValueError(
            f"{case.case_id}: unknown task category '{case.category}'."
        )

    analysis = analyze_text(case.text)
    features: dict[str, Any] = {
        "char_length": analysis.char_length,
        "word_count": analysis.word_count,
        "line_count": _line_count(case.text),
        "question_count": case.text.count("?"),
        "matched_keyword_count": len(analysis.matched_keywords),
        "read_style": is_read_style(case.text),
        "has_question_mark": "?" in case.text,
        "category": case.category,
        "difficulty": case.difficulty,
        "inferred_category": analysis.category,
        "inferred_risk": analysis.risk_level,
        "inferred_intent": analysis.intent,
    }

    assert_decision_time_features(features)
    return features


def assert_decision_time_features(features: dict[str, Any]) -> None:
    """Reject extra, missing or post-decision feature names."""
    if set(features) != set(FEATURE_NAMES):
        missing = sorted(set(FEATURE_NAMES) - set(features))
        extra = sorted(set(features) - set(FEATURE_NAMES))
        raise ValueError(
            f"Feature schema mismatch (missing={missing}, extra={extra})."
        )

    leaked = sorted(set(features) & FORBIDDEN_FEATURE_NAMES)
    if leaked:
        raise ValueError(f"Post-decision fields leaked into features: {leaked}")


def feature_vector(features: dict[str, Any]) -> list[float]:
    """Encode a feature dictionary using the fixed, data-independent schema.

    The vocabulary is static, so encoding cannot leak information from the
    validation/test split into training. Unknown categorical values map to the
    ``__other__`` bucket instead of silently disappearing.
    """
    assert_decision_time_features(features)

    vector: list[float] = []
    for name in NUMERIC_FEATURES:
        vector.append(float(features[name]))
    for name in BOOLEAN_FEATURES:
        vector.append(1.0 if features[name] else 0.0)

    for feature, values in CATEGORICAL_VOCAB.items():
        value = str(features[feature])
        if value not in values:
            value = UNKNOWN_CATEGORY
        for candidate in values:
            vector.append(1.0 if value == candidate else 0.0)

    expected_length = len(feature_vector_names())
    if len(vector) != expected_length:
        raise AssertionError(
            f"Encoded feature length {len(vector)} != {expected_length}."
        )
    return vector
