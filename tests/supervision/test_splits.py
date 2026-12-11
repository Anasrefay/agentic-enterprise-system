import pytest

from routing.supervision.splits import (
    GroupedSplitError,
    SPLITS,
    assign_case_splits,
    grouped_split,
    split_summary,
    validate_grouped_split,
)


def make_case_families(families=10, per_family=2):
    return {
        f"case-{family_index}-{case_index}": f"family-{family_index}"
        for family_index in range(families)
        for case_index in range(per_family)
    }


def test_grouped_split_keeps_every_family_in_one_split():
    case_to_family = make_case_families()
    family_splits = grouped_split(case_to_family, seed=7)
    case_to_split = assign_case_splits(case_to_family, family_splits)

    validate_grouped_split(case_to_family, case_to_split)

    for family in case_to_family.values():
        assert len({
            case_to_split[case_id]
            for case_id, value in case_to_family.items()
            if value == family
        }) == 1


def test_grouped_split_is_deterministic():
    case_to_family = make_case_families()

    first = grouped_split(case_to_family, seed=123)
    second = grouped_split(case_to_family, seed=123)
    other = grouped_split(case_to_family, seed=456)

    assert first == second
    assert first != other


def test_grouped_split_uses_all_three_splits_on_pilot_data():
    case_to_family = make_case_families(families=10, per_family=1)
    family_splits = grouped_split(case_to_family, seed=20261128)

    assert set(family_splits.values()) == set(SPLITS)


def test_locked_family_assignment_is_respected():
    case_to_family = make_case_families(families=6, per_family=2)
    locked = {"family-0": "test"}

    family_splits = grouped_split(
        case_to_family,
        seed=1,
        locked_family_splits=locked,
    )

    assert family_splits["family-0"] == "test"


def test_validate_grouped_split_rejects_family_leakage():
    case_to_family = {"a1": "a", "a2": "a", "b1": "b"}
    case_to_split = {"a1": "train", "a2": "test", "b1": "validation"}

    with pytest.raises(GroupedSplitError, match="span multiple splits"):
        validate_grouped_split(case_to_family, case_to_split)


def test_split_summary_reports_cases_and_families():
    case_to_family = make_case_families(families=3, per_family=1)
    family_splits = grouped_split(case_to_family, seed=3)
    case_to_split = assign_case_splits(case_to_family, family_splits)

    summary = split_summary(case_to_family, case_to_split)

    assert sum(int(info["cases"]) for info in summary.values()) == 3
    assert {
        family
        for info in summary.values()
        for family in info["families"]
    } == set(case_to_family.values())
