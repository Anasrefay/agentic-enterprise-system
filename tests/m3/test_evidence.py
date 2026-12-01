"""Tests for knowledge/evidence.py (Member 3)."""

from datetime import date

import pytest
from pydantic import ValidationError

from knowledge.evidence import DEFAULT_TENANT_ID, Authority, Evidence

BASE = dict(
    evidence_id="refund-policy:v2:s3",
    doc_id="refund-policy",
    section_id="3",
    text="Sample refund policy text.",
    source="corpus/refund_policy_v2.md",
    authority=Authority.OFFICIAL,
    version="2.0",
    effective_from=date(2026, 1, 1),
    effective_to=date(2026, 6, 30),
)


def make(**overrides) -> Evidence:
    return Evidence(**{**BASE, **overrides})


def test_tenant_id_defaults_to_default():
    assert make().tenant_id == DEFAULT_TENANT_ID == "default"


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2025, 12, 31), False),  # day before start
        (date(2026, 1, 1), True),     # start day is included
        (date(2026, 3, 1), True),     # inside the range
        (date(2026, 6, 30), True),    # end day is included
        (date(2026, 7, 1), False),    # day after end
    ],
)
def test_is_active_on(day, expected):
    assert make().is_active_on(day) is expected


def test_open_ended_evidence_stays_active():
    e = make(effective_to=None)
    assert e.is_active_on(date(2035, 1, 1)) is True
    assert e.is_active_on(date(2025, 12, 31)) is False


def test_rejects_end_before_start():
    with pytest.raises(ValidationError):
        make(effective_to=date(2025, 1, 1))


def test_accepts_single_day_range():
    e = make(effective_from=date(2026, 5, 5), effective_to=date(2026, 5, 5))
    assert e.is_active_on(date(2026, 5, 5)) is True


def test_rejects_unknown_field():
    with pytest.raises(ValidationError):
        make(colour="red")


def test_evidence_is_frozen():
    e = make()
    with pytest.raises(ValidationError):
        e.version = "3.0"


@pytest.mark.parametrize("field", ["text", "doc_id", "section_id", "source", "version"])
def test_rejects_empty_required_text_fields(field):
    with pytest.raises(ValidationError):
        make(**{field: ""})


@pytest.mark.parametrize("bad_id", ["", "has space", "-starts-with-dash"])
def test_rejects_bad_evidence_id(bad_id):
    with pytest.raises(ValidationError):
        make(evidence_id=bad_id)


def test_authority_rank_order():
    assert Authority.OFFICIAL.rank > Authority.GUIDELINE.rank > Authority.SUMMARY.rank


def test_authority_accepts_valid_string_and_rejects_unknown():
    assert make(authority="official").authority is Authority.OFFICIAL
    with pytest.raises(ValidationError):
        make(authority="secret")