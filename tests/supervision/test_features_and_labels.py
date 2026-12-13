import pytest

from routing.supervision.features import (
    BOOLEAN_FEATURES,
    FEATURE_NAMES,
    FORBIDDEN_FEATURE_NAMES,
    NUMERIC_FEATURES,
    assert_decision_time_features,
    extract_state_features,
    feature_vector,
    feature_vector_names,
)
from routing.supervision.labels import (
    DEFAULT_LABEL_POLICY,
    LabelPolicy,
    build_labels,
    normalize_evaluation,
)
from routing.supervision.types import RunObservation, TrainingCase


def make_case(**overrides):
    data = {
        "case_id": "C1",
        "family": "family-a",
        "text": "Calculate the profit margin and show the formula.",
        "category": "analysis",
        "difficulty": "medium",
    }
    data.update(overrides)
    return TrainingCase(**data)


def make_observation(**overrides):
    data = {
        "case_id": "C1",
        "config_id": "low",
        "status": "success",
        "timestamp": "2026-12-11T00:00:00+00:00",
        "duration_ms": 123.4,
        "cost_usd": 0.01,
        "response": "The profit margin is 42.9%.",
        "evaluation": "not_evaluated",
    }
    data.update(overrides)
    return RunObservation(**data)


def test_features_are_exactly_the_decision_time_allowlist():
    features = extract_state_features(make_case())

    assert set(features) == set(FEATURE_NAMES)
    assert not (set(features) & FORBIDDEN_FEATURE_NAMES)
    assert features["category"] == "analysis"
    assert features["difficulty"] == "medium"
    assert features["inferred_intent"] == "read"
    assert features["char_length"] > 0


def test_feature_vector_encoding_is_stable_and_consistent():
    features = extract_state_features(make_case())
    vector = feature_vector(features)

    assert len(vector) == len(feature_vector_names())
    assert feature_vector(features) == vector
    one_hot_offset = len(NUMERIC_FEATURES) + len(BOOLEAN_FEATURES)
    assert sum(vector[one_hot_offset:]) == 5.0


def test_features_do_not_change_with_family_or_outcome():
    first = extract_state_features(make_case(family="family-a"))
    second = extract_state_features(make_case(family="family-b"))

    assert first == second

    # Features are a pure function of the case, so changing labels/configs of
    # an observation cannot alter them.
    observation = make_observation(status="failed", cost_usd=None)
    assert extract_state_features(make_case()) == first
    assert build_labels(observation)["validated_success"] is False


@pytest.mark.parametrize("leaked", ["selected_model", "status", "cost_usd", "family"])
def test_feature_guard_rejects_post_decision_fields(leaked):
    features = extract_state_features(make_case())
    features[leaked] = "leak"

    with pytest.raises(ValueError, match="Feature schema mismatch|leaked"):
        assert_decision_time_features(features)


def test_unknown_category_is_rejected():
    with pytest.raises(ValueError, match="unknown task category"):
        extract_state_features(make_case(category="not_a_category"))


def test_labels_success_with_pending_evaluation_is_unknown():
    labels = build_labels(make_observation(evaluation="pending"))

    # v2 policy: execution alone is not verified business success.
    assert labels["validated_success"] is None
    assert labels["execution_success"] is True
    assert labels["validation_status"] == "pending"
    assert labels["validation_basis"] == "unvalidated"
    assert labels["duration_ms"] == 123.4
    assert labels["cost_usd"] == 0.01


def test_labels_explicit_evaluation_wins_over_execution_success():
    passed = build_labels(make_observation(evaluation="pass"))
    failed = build_labels(make_observation(evaluation="fail"))

    assert passed["validated_success"] is True
    assert passed["validation_basis"] == "evaluation"
    assert failed["validated_success"] is False
    assert failed["validation_basis"] == "evaluation"


def test_labels_can_accept_pending_evaluation_as_success():
    policy = LabelPolicy(accept_pending_evaluation_as_success=True)
    labels = build_labels(make_observation(evaluation="pending"), policy)

    assert labels["validated_success"] is True
    assert labels["validation_basis"] == "execution_only"


def test_failure_keeps_duration_and_marks_cost_unknown():
    labels = build_labels(make_observation(
        status="failed",
        response=None,
        cost_usd=None,
        duration_ms=987.6,
        error_type="RuntimeError",
    ))

    assert labels["validated_success"] is False
    assert labels["execution_success"] is False
    assert labels["validation_basis"] == "execution_failure"
    assert labels["duration_ms"] == 987.6
    assert labels["duration_known"] is True
    assert labels["cost_usd"] is None
    assert labels["cost_known"] is False
    assert labels["error_type"] == "RuntimeError"


def test_empty_response_is_a_failure_even_if_status_says_success():
    labels = build_labels(make_observation(response="   "))

    assert labels["execution_success"] is False
    assert labels["validated_success"] is False


def test_default_policy_is_the_documented_policy():
    assert DEFAULT_LABEL_POLICY.accept_pending_evaluation_as_success is False
    assert normalize_evaluation("PASSED") == "pass"
    assert normalize_evaluation("failed") == "fail"
    assert normalize_evaluation(None) == "not_evaluated"
