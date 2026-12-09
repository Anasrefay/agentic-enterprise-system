import pytest

from knowledge.parser import load_corpus
from knowledge.reason_codes import (
    MESSAGE_TO_CODE, REASON_SECTIONS, evidence_id_for, evidence_id_for_message,
    reason_code_from_message,
)

CURRENT = {e.evidence_id for e in load_corpus()}


@pytest.mark.parametrize("code", sorted(REASON_SECTIONS))
def test_every_reason_code_points_to_a_real_section(code):
    assert evidence_id_for(code) in CURRENT


def test_every_message_has_a_known_code():
    assert set(MESSAGE_TO_CODE.values()) <= set(REASON_SECTIONS)


def test_known_message_maps_to_section():
    assert evidence_id_for_message("Order is outside the return window.") == "refund-policy:2.0:3"


def test_message_with_no_policy_section():
    assert reason_code_from_message("Order not found.") is None
    assert evidence_id_for_message("Order not found.") is None
    assert evidence_id_for("no_such_code") is None


def test_version_can_be_overridden():
    assert evidence_id_for("outside_return_window", "1.0") == "refund-policy:1.0:3"