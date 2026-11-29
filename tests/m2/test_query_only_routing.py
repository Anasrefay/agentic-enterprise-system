import pytest

from routing.query_only_routing import analyze_text, make_query_only_route_decision
from routing.routing_rules import VALID_CATEGORIES, make_route_decision


def test_short_question_routes_to_low_model_without_safety_gates():
    decision = make_query_only_route_decision(
        "Q1",
        "What are the opening hours?",
    )

    assert decision.selected_model == "low"
    assert decision.requires_verification is False
    assert decision.requires_human_approval is False
    assert decision.policy_version == "query-only-1.0"
    assert "query-only" in decision.reason.lower()


def test_analysis_reports_length_intent_category_and_risk():
    analysis = analyze_text("What are the opening hours?")

    assert analysis.char_length == len("What are the opening hours?")
    assert analysis.word_count == 5
    assert analysis.intent == "read"
    assert analysis.category == "query"
    assert analysis.risk_level == "low"
    assert "what" in analysis.matched_keywords


def test_long_read_only_text_escalates_to_medium_model():
    text = "Describe the process. " * 50

    decision = make_query_only_route_decision("Q2", text)

    assert decision.selected_model == "medium"
    assert decision.requires_human_approval is False


def test_write_intent_escalates_to_high_and_verification():
    decision = make_query_only_route_decision(
        "Q3",
        "Please update the customer record in the system.",
    )

    assert decision.selected_model == "high"
    assert decision.requires_verification is True
    assert decision.requires_human_approval is False

    analysis = analyze_text("Please update the customer record in the system.")
    assert analysis.intent == "write"


def test_informational_mentions_are_not_write_intent():
    payment_terms = analyze_text("Compare suppliers using price and payment terms.")
    logical_order = analyze_text("Put the steps in a logical order.")

    assert payment_terms.intent == "read"
    assert payment_terms.risk_level == "low"
    assert logical_order.intent == "read"
    assert logical_order.risk_level == "low"


def test_critical_keywords_require_human_approval():
    decision = make_query_only_route_decision(
        "Q4",
        "Approve the $50,000 payment now.",
    )

    assert decision.selected_model == "high"
    assert decision.requires_verification is True
    assert decision.requires_human_approval is True


def test_recovery_keywords_select_high_model():
    decision = make_query_only_route_decision(
        "Q5",
        "A research task failed because of a temporary network error. "
        "Suggest a safe recovery procedure.",
    )

    assert decision.selected_model == "high"
    assert decision.requires_verification is True
    assert decision.requires_human_approval is False


def test_query_category_is_valid_for_rule_based_routing():
    assert "query" in VALID_CATEGORIES

    decision = make_route_decision("Q6", "query", "low")
    assert decision.selected_model == "low"


@pytest.mark.parametrize("text", ["", "   ", None, 123])
def test_empty_or_non_string_text_is_rejected(text):
    with pytest.raises(ValueError, match="non-empty string"):
        analyze_text(text)


@pytest.mark.parametrize("text", [
    "Reset my password.",
    "Grant admin access to user bob.",
    "Upload the signed report.",
])
def test_expanded_write_keywords_are_not_low_risk_read_only_queries(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("W", text)

    assert analysis.intent == "write"
    assert analysis.category != "query"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"
    assert decision.requires_verification is True


@pytest.mark.parametrize(("text", "canonical"), [
    ("Refunded the customer yesterday.", "refund"),
    ("Delete the old records.", "delete"),
    ("Payments were sent yesterday.", "payment"),
])
def test_inflected_write_keywords_keep_write_intent(text, canonical):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("I", text)

    assert analysis.intent == "write"
    assert canonical in analysis.matched_keywords
    assert decision.selected_model == "high"


@pytest.mark.parametrize("text", [
    "Handle the pending request.",
    "Process this document now.",
    "Follow up tomorrow.",
])
def test_unknown_imperative_defaults_to_at_least_medium_risk(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("F", text)

    assert analysis.category != "query"
    assert analysis.risk_level in {"medium", "high", "critical"}
    assert decision.selected_model in {"medium", "high"}


@pytest.mark.parametrize("text", [
    "What is the issue with this order?",
    "Why does the log show an error?",
    "How can I change the status?",
])
def test_ambiguous_words_do_not_escalate_read_questions(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("A", text)

    assert analysis.intent == "read"
    assert analysis.category == "query"
    assert analysis.risk_level == "low"
    assert decision.selected_model == "low"
    assert decision.requires_verification is False
    assert decision.requires_human_approval is False


@pytest.mark.parametrize("text", [
    "Issue a refund.",
    "Change the order.",
    "Log the error.",
])
def test_ambiguous_words_count_only_with_managed_objects(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("A2", text)

    assert analysis.intent == "write"
    assert analysis.category != "query"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"


@pytest.mark.parametrize("text", [
    "Deactivate user bob.",
    "Lock the account.",
    "Close the account.",
    "Terminate the user.",
    "Rename the file.",
    "Move the file to archive.",
    "Merge the records.",
    "Export the transaction history.",
])
def test_additional_write_verbs_are_not_low_risk_queries(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("W2", text)

    assert analysis.intent == "write"
    assert analysis.category != "query"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"
    assert decision.requires_verification is True


@pytest.mark.parametrize("text", [
    "Review the account.",
    "Payment terms.",
    "User record.",
])
def test_managed_object_words_do_not_disable_fail_safe(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("F2", text)

    assert analysis.category != "query"
    assert analysis.risk_level in {"medium", "high", "critical"}
    assert decision.selected_model in {"medium", "high"}


@pytest.mark.parametrize("text", [
    "Suspended the user.",
    "Restored the file.",
    "Reopened the ticket.",
    "Deployed the service.",
    "Imported the records.",
    "Synced the account.",
    "Unlocked the account.",
    "Archived the old invoices.",
])
def test_new_write_verb_inflections_are_writes(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("W3", text)

    assert analysis.intent == "write"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"


@pytest.mark.parametrize("text", [
    "Wire $200 to supplier.",
    "Freeze the card.",
    "Wipe the database.",
])
def test_financial_and_destructive_writes_require_verification(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("S3", text)

    assert analysis.intent == "write"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"
    assert decision.requires_verification is True


@pytest.mark.parametrize("text", [
    "Wire $200 to supplier.",
    "Wire 200 dollars to supplier.",
    "Wire USD 200 to supplier.",
    "Wipe the database.",
    "Drop the table.",
    "Truncate the backup.",
    "Purge the ledger.",
    "Charge the card.",
    "Debit the account.",
    "Void the payment.",
    "Reverse the payment.",
])
def test_destructive_financial_verbs_escalate_in_context(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("C3", text)

    assert analysis.risk_level == "critical"
    assert decision.selected_model == "high"
    assert decision.requires_verification is True
    assert decision.requires_human_approval is True


@pytest.mark.parametrize("text", [
    "What is a wire transfer?",
    "What is the issue with this order?",
    "What are the opening hours?",
])
def test_read_questions_stay_query_low(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("R3", text)

    assert analysis.intent == "read"
    assert analysis.category == "query"
    assert analysis.risk_level == "low"
    assert decision.selected_model == "low"
    assert decision.requires_verification is False
    assert decision.requires_human_approval is False


@pytest.mark.parametrize("text", [
    "Wired $200 to supplier.",
    "Froze the card.",
    "Wiped the database.",
    "Dropped the table.",
    "Truncated the backup.",
    "Purged the ledger.",
    "Erased the credentials.",
    "Destroyed the record.",
    "Charged the card.",
    "Debited the account.",
    "Reversed the payment.",
    "Voided the invoice.",
    "Withdrew $50.",
    "Deposited $50.",
    "Blocked the user.",
    "Unblocked the account.",
    "Banned the user.",
    "Escalated the incident.",
    "Shut down the server.",
])
def test_new_financial_destructive_inflections_are_writes(text):
    analysis = analyze_text(text)
    decision = make_query_only_route_decision("W4", text)

    assert analysis.intent == "write"
    assert analysis.risk_level in {"high", "critical"}
    assert decision.selected_model == "high"
    assert decision.requires_verification is True
