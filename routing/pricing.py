"""Versioned pricing table lookup (``configs/pricing.yaml``).

Provider-reported ``response_cost`` is always preferred (status ``measured``).
This table is only a fallback: a cost computed from it is labelled
``estimated`` with its source recorded, and models with no entry yield
``unavailable`` with cost ``None`` -- never a guessed zero.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PRICING_FILE = PROJECT_ROOT / "configs" / "pricing.yaml"


@lru_cache(maxsize=8)
def _load(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as file:
        doc = yaml.safe_load(file) or {}
    return doc if isinstance(doc, dict) else {}


def pricing_version(path: Path | str = DEFAULT_PRICING_FILE) -> str:
    return str(_load(str(path)).get("version", "unknown"))


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    cached_tokens: int = 0,
    pricing_path: Path | str = DEFAULT_PRICING_FILE,
) -> tuple[float | None, str]:
    """Estimate USD cost for one call, or ``(None, "unavailable")``."""
    doc = _load(str(pricing_path))
    entry = (doc.get("models") or {}).get(model)
    if not isinstance(entry, dict):
        return None, "unavailable"
    try:
        in_rate = float(entry["input_per_million_usd"])
        out_rate = float(entry["output_per_million_usd"])
    except (KeyError, TypeError, ValueError):
        return None, "unavailable"
    uncached_input = max(0, int(input_tokens) - int(cached_tokens))
    cost = (
        uncached_input * in_rate
        + int(cached_tokens) * float(entry.get("cached_input_per_million_usd", in_rate))
        + int(output_tokens) * out_rate
    ) / 1_000_000.0
    source = (
        f"{entry.get('source', 'configs/pricing.yaml')} "
        f"(pricing {doc.get('version', 'unknown')}, effective {entry.get('effective_date', 'unknown')})"
    )
    return round(cost, 10), source
