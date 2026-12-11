"""Typed records used by the routing supervision pipeline.

The records are deliberately plain dataclasses (not Pydantic models) so the
pipeline can run offline with only the project's existing YAML dependency.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


DATASET_SCHEMA_VERSION = "routing-supervision-dataset-v1"
OBSERVATION_SCHEMA_VERSION = "routing-supervision-observation-v1"
CANDIDATE_SCHEMA_VERSION = "routing-supervision-candidates-v1"


@dataclass(frozen=True)
class TrainingCase:
    """A decision-time scenario.

    ``family`` is used only for grouped splitting. It is never exposed as a
    model feature, otherwise the split guarantee would be trivially leaky.
    """

    case_id: str
    family: str
    text: str
    category: str
    difficulty: str
    source: str = ""

    def __post_init__(self) -> None:
        if not self.case_id.strip():
            raise ValueError("case_id must be non-empty.")
        if not self.family.strip():
            raise ValueError(f"{self.case_id}: family must be non-empty.")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError(f"{self.case_id}: text must be a non-empty string.")
        if self.difficulty not in {"easy", "medium", "hard"}:
            raise ValueError(
                f"{self.case_id}: unsupported difficulty '{self.difficulty}'."
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateConfig:
    """One configuration the router may choose at decision time."""

    config_id: str
    model_alias: str
    candidate_version: str = CANDIDATE_SCHEMA_VERSION
    description: str = ""

    def __post_init__(self) -> None:
        if not self.config_id.strip():
            raise ValueError("config_id must be non-empty.")
        if not self.model_alias.strip():
            raise ValueError(f"{self.config_id}: model_alias must be non-empty.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RunObservation:
    """Raw outcome of running one case with one candidate configuration.

    Failures are first-class observations. ``duration_ms`` may be ``None`` for
    legacy records that did not measure failure latency; new runs always record
    it, and the dataset labels make the missing value explicit.
    """

    case_id: str
    config_id: str
    status: str
    timestamp: str
    duration_ms: float | None = None
    cost_usd: float | None = None
    response: str | None = None
    error: str | None = None
    error_type: str | None = None
    evaluation: str | None = None
    repeat_index: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    provider_latency_ms: float | None = None
    requested_model: str | None = None
    resolved_model: str | None = None
    run_batch_id: str = ""
    source: str = ""
    schema_version: str = OBSERVATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.status not in {"success", "failed"}:
            raise ValueError(
                f"{self.case_id}/{self.config_id}: status must be "
                f"'success' or 'failed', got {self.status!r}."
            )
        if self.repeat_index < 0:
            raise ValueError("repeat_index must be >= 0.")

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.case_id, self.config_id, self.repeat_index)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["key"] = list(self.key)
        return data


@dataclass(frozen=True)
class DatasetBuildResult:
    """Paths and summary returned by :func:`build_dataset`."""

    dataset_dir: str
    rows_path: str
    manifest_path: str
    manifest: dict[str, Any] = field(default_factory=dict)
