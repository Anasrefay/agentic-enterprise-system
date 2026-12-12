""" M5 hard-mask interface.

A hard mask removes candidates that are NOT allowed before any scoring happens.
M5 can later replace DefaultHardMaskPolicy with its own class that has the
same apply method; nothing else in the selector needs to change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol, Sequence

# Candidate tiers ordered from cheapest/weakest to strongest/most capable.
TIER_ORDER: tuple[str, ...] = ("low", "medium", "high")
HIGH_RISK_LEVELS = frozenset({"high", "critical"})


@dataclass(frozen=True)
class MaskContext:
    """Decision-time constraints and safety signals checked by the hard masks."""

    risk_level: str                                  # "low", "medium", "high", or "critical"
    intent: str = "read"                             # "read" or "write"
    remaining_budget_usd: float | None = None        # None means no budget limit
    allowed_models: tuple[str, ...] | None = None    # None means all tiers are allowed


@dataclass(frozen=True)
class MaskResult:
    """Output of applying hard masks: which tiers survived and why others were cut."""

    feasible: tuple[str, ...]
    masked: dict[str, str]  # candidate_tier -> reason it was removed

    @property
    def blocked(self) -> bool:
        """True when every candidate was removed (caller must block or escalate)."""
        return len(self.feasible) == 0


class HardMaskPolicy(Protocol):
    """Contract that any M5 mask policy class must follow."""

    def apply(
        self,
        context: MaskContext,
        candidates: Sequence[str],
        estimated_costs: Mapping[str, float],
    ) -> MaskResult: ...


class DefaultHardMaskPolicy:
    """Deterministic safety and budget rules applied in priority order."""

    def apply(
        self,
        context: MaskContext,
        candidates: Sequence[str],
        estimated_costs: Mapping[str, float],
    ) -> MaskResult:
        feasible: list[str] = []
        masked: dict[str, str] = {}

        is_risky_action = (
            context.risk_level in HIGH_RISK_LEVELS
            or context.intent == "write"
        )

        for candidate in candidates:
            # Rule 1: Explicit allow-list restriction.
            not_in_allowlist = (
                context.allowed_models is not None
                and candidate not in context.allowed_models
            )
            if not_in_allowlist:
                masked[candidate] = "not_in_allowed_models"
                continue

            # Rule 2: Never allow the weakest tier ("low") on risky or write actions.
            if candidate == "low" and is_risky_action:
                masked[candidate] = "low_tier_blocked_for_risky_action"
                continue

            # Rule 3: Respect remaining budget when a budget cap is set.
            candidate_cost = estimated_costs.get(candidate, 0.0)
            exceeds_budget = (
                context.remaining_budget_usd is not None
                and candidate_cost > context.remaining_budget_usd
            )
            if exceeds_budget:
                masked[candidate] = "over_budget"
                continue

            # Passed all checks.
            feasible.append(candidate)

        return MaskResult(feasible=tuple(feasible), masked=masked)


def resolve_choice(preferred: str, feasible: Sequence[str]) -> str | None:
    """Keep preferred if allowed; otherwise escalate to the next STRONGER allowed tier.

    Returns None when no suitable tier is allowed (caller must block/escalate).
    """
    if preferred in feasible:
        return preferred

    if preferred not in TIER_ORDER:
        return None

    preferred_index = TIER_ORDER.index(preferred)
    for index in range(preferred_index + 1, len(TIER_ORDER)):
        stronger_tier = TIER_ORDER[index]
        if stronger_tier in feasible:
            return stronger_tier

    return None