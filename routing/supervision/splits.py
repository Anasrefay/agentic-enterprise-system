"""Grouped splitting by scenario family.

A scenario family is a set of cases that share a template, domain or failure
mode (for example all variants of a supplier-evaluation task). Every case in a
family must land in exactly one split. This prevents near-duplicate scenarios
from appearing in both training and evaluation, which would make the learned
router look better than it is.
"""

from __future__ import annotations

import hashlib
from typing import Iterable, Mapping


SPLITS: tuple[str, ...] = ("train", "validation", "test")
DEFAULT_SPLIT_SEED = 20261128
DEFAULT_SPLIT_RATIOS: dict[str, float] = {
    "train": 0.6,
    "validation": 0.2,
    "test": 0.2,
}


class GroupedSplitError(ValueError):
    """Raised when a split assignment violates the family grouping rule."""


def _stable_order(seed: int, family: str) -> str:
    return hashlib.sha256(f"{seed}:{family}".encode("utf-8")).hexdigest()


def _family_sizes(case_to_family: Mapping[str, str]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for family in case_to_family.values():
        sizes[family] = sizes.get(family, 0) + 1
    return sizes


def _validate_ratios(ratios: Mapping[str, float]) -> None:
    if set(ratios) != set(SPLITS):
        raise ValueError(f"Split ratios must define exactly {SPLITS}.")
    if any(value <= 0 for value in ratios.values()):
        raise ValueError("Every split ratio must be positive.")
    total = sum(ratios.values())
    if abs(total - 1.0) > 1e-9:
        raise ValueError(f"Split ratios must sum to 1.0, got {total}.")


def grouped_split(
    case_to_family: Mapping[str, str],
    *,
    seed: int = DEFAULT_SPLIT_SEED,
    ratios: Mapping[str, float] = DEFAULT_SPLIT_RATIOS,
    locked_family_splits: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Assign whole families to splits, deterministically.

    Args:
        case_to_family: Mapping from case id to scenario family.
        seed: Deterministic shuffle seed.
        ratios: Target case proportions for train/validation/test.
        locked_family_splits: Family assignments to keep from an earlier
            dataset version. New cases in a locked family inherit its split.

    Returns:
        Mapping from family name to split name.
    """
    _validate_ratios(ratios)
    if not case_to_family:
        return {}

    families = sorted(set(case_to_family.values()))
    sizes = _family_sizes(case_to_family)
    total_cases = sum(sizes.values())
    targets = {split: ratios[split] * total_cases for split in SPLITS}

    locked = dict(locked_family_splits or {})
    invalid = {
        family: split
        for family, split in locked.items()
        if family in sizes and split not in SPLITS
    }
    if invalid:
        raise ValueError(f"Invalid locked split assignments: {invalid}")

    assignment: dict[str, str] = {}
    assigned_cases = {split: 0 for split in SPLITS}

    for family in families:
        if family in locked:
            split = locked[family]
            assignment[family] = split
            assigned_cases[split] += sizes[family]

    ordered = sorted(
        (family for family in families if family not in assignment),
        key=lambda family: _stable_order(seed, family),
    )
    split_rank = {split: index for index, split in enumerate(SPLITS)}

    for family in ordered:
        split = max(
            SPLITS,
            key=lambda candidate: (
                targets[candidate] - assigned_cases[candidate],
                -split_rank[candidate],
            ),
        )
        assignment[family] = split
        assigned_cases[split] += sizes[family]

    # If a split is empty while another split owns more than one family, move
    # the smallest unlocked family. This keeps grouped splitting useful on
    # small pilot datasets without ever splitting a family.
    for empty_split in SPLITS:
        if assigned_cases[empty_split] > 0 or len(SPLITS) > len(families):
            continue

        donors = [
            split for split in SPLITS
            if assigned_cases[split] > 0
            and any(
                assignment[family] == split
                for family in families
                if family not in locked
            )
            and sum(1 for family in families if assignment[family] == split) > 1
        ]
        if not donors:
            continue

        donor = max(donors, key=lambda split: (assigned_cases[split], split_rank[split]))
        movable = [
            family for family in families
            if assignment[family] == donor and family not in locked
        ]
        if not movable:
            continue

        family = min(
            movable,
            key=lambda candidate: (sizes[candidate], _stable_order(seed, candidate)),
        )
        assignment[family] = empty_split
        assigned_cases[donor] -= sizes[family]
        assigned_cases[empty_split] += sizes[family]

    validate_grouped_split(
        case_to_family,
        {case_id: assignment[family] for case_id, family in case_to_family.items()},
    )
    return assignment


def assign_case_splits(
    case_to_family: Mapping[str, str],
    family_splits: Mapping[str, str],
) -> dict[str, str]:
    """Expand family assignments to case assignments."""
    missing = sorted(set(case_to_family.values()) - set(family_splits))
    if missing:
        raise GroupedSplitError(f"Families without a split assignment: {missing}")

    return {
        case_id: family_splits[family]
        for case_id, family in case_to_family.items()
    }


def validate_grouped_split(
    case_to_family: Mapping[str, str],
    case_to_split: Mapping[str, str],
) -> None:
    """Raise if any family spans more than one split."""
    if set(case_to_family) != set(case_to_split):
        missing = sorted(set(case_to_family) - set(case_to_split))
        extra = sorted(set(case_to_split) - set(case_to_family))
        raise GroupedSplitError(
            f"Split assignment mismatch (missing={missing}, extra={extra})."
        )

    family_splits: dict[str, set[str]] = {}
    for case_id, family in case_to_family.items():
        family_splits.setdefault(family, set()).add(case_to_split[case_id])

    leaked = {
        family: sorted(splits)
        for family, splits in family_splits.items()
        if len(splits) > 1
    }
    if leaked:
        raise GroupedSplitError(
            f"Scenario families span multiple splits: {leaked}"
        )


def split_summary(
    case_to_family: Mapping[str, str],
    case_to_split: Mapping[str, str],
) -> dict[str, dict[str, object]]:
    """Return per-split family/case counts for the manifest."""
    summary: dict[str, dict[str, object]] = {
        split: {"cases": 0, "families": []} for split in SPLITS
    }
    for case_id, family in case_to_family.items():
        split = case_to_split[case_id]
        summary[split]["cases"] = int(summary[split]["cases"]) + 1
        families = summary[split]["families"]
        assert isinstance(families, list)
        if family not in families:
            families.append(family)

    for split in SPLITS:
        families = summary[split]["families"]
        assert isinstance(families, list)
        families.sort()
    return summary


def iter_family_cases(case_to_family: Mapping[str, str]) -> Iterable[tuple[str, tuple[str, ...]]]:
    """Yield ``(family, sorted case ids)`` pairs in deterministic order."""
    by_family: dict[str, list[str]] = {}
    for case_id, family in case_to_family.items():
        by_family.setdefault(family, []).append(case_id)
    for family in sorted(by_family):
        yield family, tuple(sorted(by_family[family]))
