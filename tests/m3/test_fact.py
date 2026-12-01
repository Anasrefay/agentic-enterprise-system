"""Tests for knowledge/fact.py (Member 3)."""

import pytest
from pydantic import ValidationError

from knowledge.evidence import DEFAULT_TENANT_ID
from knowledge.fact import FactRecord, FactSource

BASE = dict(
    fact_id="order-1001.quantity",
    claim="Order 1001 has quantity 4.",
    source_type=FactSource.RECORD,
    source_ref="orders:1001",
    confidence=0.9,
)


def make(**overrides) -> FactRecord:
    return FactRecord(**{**BASE, **overrides})


def test_defaults():
    f = make()
    assert f.tenant_id == DEFAULT_TENANT_ID == "default"
    assert f.depends_on == ()


def test_recorded_at_is_timezone_aware():
    assert make().recorded_at.tzinfo is not None


@pytest.mark.parametrize("bad", [-0.1, 1.5])
def test_rejects_confidence_outside_0_1(bad):
    with pytest.raises(ValidationError):
        make(confidence=bad)


@pytest.mark.parametrize("edge", [0.0, 1.0])
def test_accepts_confidence_boundaries(edge):
    assert make(confidence=edge).confidence == edge


def test_rejects_self_dependency():
    with pytest.raises(ValidationError):
        make(depends_on=["order-1001.quantity"])


def test_rejects_duplicate_dependencies():
    with pytest.raises(ValidationError):
        make(depends_on=["a", "a"])


def test_rejects_empty_dependency_id():
    with pytest.raises(ValidationError):
        make(depends_on=[""])


def test_depends_on_list_becomes_tuple():
    assert make(depends_on=["a", "b"]).depends_on == ("a", "b")


def test_rejects_unknown_field():
    with pytest.raises(ValidationError):
        make(colour="red")


@pytest.mark.parametrize("value", ["evidence", "record", "step"])
def test_source_type_accepts_valid_strings(value):
    assert make(source_type=value).source_type is FactSource(value)


def test_source_type_rejects_unknown_value():
    with pytest.raises(ValidationError):
        make(source_type="email")


def test_fact_record_is_frozen():
    f = make()
    with pytest.raises(ValidationError):
        f.claim = "changed"


@pytest.mark.parametrize("field", ["claim", "source_ref"])
def test_rejects_empty_required_text_fields(field):
    with pytest.raises(ValidationError):
        make(**{field: ""})


@pytest.mark.parametrize("bad_id", ["", "has space", "-starts-with-dash"])
def test_rejects_bad_fact_id(bad_id):
    with pytest.raises(ValidationError):
        make(fact_id=bad_id)