from knowledge.reason_codes import NO_POLICY, REASON_SECTIONS, evidence_id_for


def test_all_known_codes_have_an_explicit_policy_decision():
    assert REASON_SECTIONS
    assert NO_POLICY
    assert not (set(REASON_SECTIONS) & set(NO_POLICY))


def test_known_code_maps_to_policy_section():
    assert evidence_id_for("outside_return_window") == "refund-policy:2.0:3"


def test_unknown_code_has_no_policy_section():
    assert evidence_id_for("no_such_code") is None


def test_version_can_be_overridden():
    assert evidence_id_for("outside_return_window", "1.0") == "refund-policy:1.0:3"
