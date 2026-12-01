"""FactRecord schema: one verified claim with its source and dependencies.

Owned by Member 3. Not to be confused with orchestration.contracts.step_result.Fact
(Member 1), which is the lightweight fact a node returns. A FactRecord is what the
shared fact ledger stores: it points to the exact Evidence or business record that
supports the claim and lists the other facts it depends on.
"""

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge.evidence import DEFAULT_TENANT_ID

FACT_SCHEMA_VERSION = "1.0"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FactSource(str, Enum):
    EVIDENCE = "evidence"  # source_ref is an Evidence.evidence_id (policy text)
    RECORD = "record"      # source_ref identifies a business record (database row)
    STEP = "step"          # source_ref is a plan node_id that produced the fact


class FactRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    schema_version: str = FACT_SCHEMA_VERSION
    fact_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    tenant_id: str = Field(default=DEFAULT_TENANT_ID, min_length=1)
    claim: str = Field(min_length=1)
    source_type: FactSource
    source_ref: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    depends_on: tuple[str, ...] = ()  # fact_ids this fact relies on
    recorded_at: datetime = Field(default_factory=_utcnow)

    @model_validator(mode="after")
    def _check(self) -> "FactRecord":
        if any(not dep.strip() for dep in self.depends_on):
            raise ValueError("depends_on must not contain empty ids")
        if self.fact_id in self.depends_on:
            raise ValueError(f"fact '{self.fact_id}' depends on itself")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError(f"fact '{self.fact_id}' has duplicate dependencies")
        return self