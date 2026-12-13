"""Typed records used by the routing supervision pipeline.

The records are deliberately plain dataclasses (not Pydantic models) so the
pipeline can run offline with only the project's existing YAML dependency.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


DATASET_SCHEMA_VERSION = "routing-supervision-dataset-v2"
OBSERVATION_SCHEMA_VERSION = "routing-supervision-observation-v2"
CANDIDATE_SCHEMA_VERSION = "routing-supervision-candidates-v1"
STEP_SCHEMA_VERSION = "routing-supervision-step-v2"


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
    scenario_type: str = "single_shot"  # single_shot | multi_step
    expected_checks: tuple[str, ...] = ()
    verify_contains: tuple[str, ...] = ()
    workflow: dict[str, Any] | None = None  # Plan definition for multi_step
    source_kind: str = "existing"  # existing | generated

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
    provider: str = ""
    execution_pattern: str = "single_call"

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
    # v2: provenance + infrastructure/execution separation + cost status.
    task_id: str = ""
    run_id: str = ""
    attempt_id: str = ""
    provider: str = ""
    failure_category: str | None = None
    http_status: int | None = None
    retry_count: int = 0
    recovery_status: str = ""  # recovered | unresolved | not_required
    cached_tokens: int = 0
    cost_status: str = "unavailable"  # measured | estimated | unavailable | partial
    pricing_source: str = ""
    scenario_type: str = "single_shot"
    step_count: int = 0
    # Phase A: separate structural checks from verified correctness.
    structural_pass: bool | None = None
    verification_kind: str = ""  # "" | "structural" | "evaluation"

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

    @property
    def is_infrastructure_failure(self) -> bool:
        from routing.provider_errors import is_infrastructure

        return self.status == "failed" and is_infrastructure(self.failure_category)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["key"] = list(self.key)
        return data


@dataclass(frozen=True)
class StepObservation:
    """One real routing decision + execution for one workflow node.

    Written only when the step actually ran through the DAG executor.
    ``pre_decision_features`` are captured before the node executes and must
    never contain the current step's own outcome.
    """

    step_record_id: str
    run_id: str
    case_id: str
    config_id: str
    node_id: str
    step_index: int
    timestamp: str
    status: str  # success | failed
    role: str = ""
    step_type: str = ""
    depends_on: tuple[str, ...] = ()
    step_instruction: str = ""
    pre_decision_features: dict[str, Any] = field(default_factory=dict)
    selected_model_tier: str = ""
    execution_pattern: str = "single_call"
    side_effect_class: str = "read"
    requires_approval: bool = False
    decision_reason: str = ""
    duration_ms: float | None = None
    cost_usd: float | None = None
    cost_status: str = "unavailable"
    pricing_source: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    provider: str = ""
    requested_model: str | None = None
    resolved_model: str | None = None
    attempt: int = 1
    retry_count: int = 0
    verified_success: bool | None = None
    verification_basis: str = "not_evaluated"
    failure_category: str | None = None
    http_status: int | None = None
    error: str | None = None
    error_type: str | None = None
    run_complete: bool = False
    scenario_type: str = "multi_step"
    schema_version: str = STEP_SCHEMA_VERSION
    # Phase A: persisted step output and exact prompt (secret-redacted).
    # Historical v1 records lack these and load as None.
    output_content: str | None = None
    prompt: str | None = None
    structural_pass: bool | None = None

    def __post_init__(self) -> None:
        if self.status not in {"success", "failed"}:
            raise ValueError(f"step status must be success/failed, got {self.status!r}")

    @property
    def is_infrastructure_failure(self) -> bool:
        from routing.provider_errors import is_infrastructure

        return self.status == "failed" and is_infrastructure(self.failure_category)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DatasetBuildResult:
    """Paths and summary returned by :func:`build_dataset`."""

    dataset_dir: str
    rows_path: str
    manifest_path: str
    manifest: dict[str, Any] = field(default_factory=dict)
