"""Load a built dataset as arrays for model training/evaluation.

The pipeline already validates and stores encoded vectors. This module is the
small convenience layer a learned router needs: rows filtered by split, a
feature matrix, labels, and the family group for grouped cross-validation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from routing.supervision.io import read_jsonl
from routing.supervision.splits import SPLITS


@dataclass(frozen=True)
class DatasetView:
    dataset_dir: str
    split: str | None
    rows: tuple[dict[str, Any], ...]
    feature_names: tuple[str, ...]
    X: tuple[tuple[float, ...], ...]
    validated_success: tuple[bool | None, ...]
    cost_usd: tuple[float | None, ...]
    duration_ms: tuple[float | None, ...]
    case_ids: tuple[str, ...]
    config_ids: tuple[str, ...]
    families: tuple[str, ...]

    def __len__(self) -> int:
        return len(self.rows)


def load_dataset_view(
    dataset_dir: Path | str,
    split: str | None = None,
) -> DatasetView:
    """Load rows and arrays, optionally keeping one split."""
    if split is not None and split not in SPLITS:
        raise ValueError(f"Unknown split '{split}'. Available: {SPLITS}")

    dataset_dir = Path(dataset_dir)
    manifest_path = dataset_dir / "manifest.json"
    schema_path = dataset_dir / "feature_schema.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    rows = [
        row for row in read_jsonl(dataset_dir / "rows.jsonl")
        if split is None or row.get("split") == split
    ]

    feature_names = tuple(schema["vector_features"])
    X: list[tuple[float, ...]] = []
    for row in rows:
        vector = tuple(float(value) for value in row["feature_vector"])
        if len(vector) != len(feature_names):
            raise ValueError(
                f"{row.get('row_id')}: vector length {len(vector)} does not "
                f"match feature schema length {len(feature_names)}."
            )
        X.append(vector)

    def values(key: str) -> tuple[Any, ...]:
        return tuple(row["labels"].get(key) for row in rows)

    return DatasetView(
        dataset_dir=str(dataset_dir),
        split=split,
        rows=tuple(rows),
        feature_names=feature_names,
        X=tuple(X),
        validated_success=tuple(
            None if value is None else bool(value)
            for value in values("validated_success")
        ),
        cost_usd=tuple(values("cost_usd")),
        duration_ms=tuple(values("duration_ms")),
        case_ids=tuple(row["case_id"] for row in rows),
        config_ids=tuple(row["config_id"] for row in rows),
        families=tuple(row["family"] for row in rows),
    )


def available_splits(dataset_dir: Path | str) -> tuple[str, ...]:
    """Return the splits that contain at least one row."""
    rows = read_jsonl(Path(dataset_dir) / "rows.jsonl")
    present = {row.get("split") for row in rows}
    return tuple(split for split in SPLITS if split in present)


def group_values(dataset_dir: Path | str) -> tuple[str, ...]:
    """Return one group value per row (the scenario family)."""
    return tuple(
        row["family"]
        for row in read_jsonl(Path(dataset_dir) / "rows.jsonl")
    )
