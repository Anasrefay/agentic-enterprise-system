"""Evidence schema: one retrievable piece of policy evidence.

Owned by Member 3. Each record carries the metadata needed to decide whether
it may be used: which tenant it belongs to, how authoritative it is, which
version it is, and the dates between which it is active.
"""

from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

EVIDENCE_SCHEMA_VERSION = "1.0"
DEFAULT_TENANT_ID = "default"


class Authority(str, Enum):
    OFFICIAL = "official"      # signed-off policy text
    GUIDELINE = "guideline"    # internal guidance
    SUMMARY = "summary"        # derived / paraphrased text

    @property
    def rank(self) -> int:
        """Higher rank wins when two pieces of evidence conflict."""
        return {"official": 3, "guideline": 2, "summary": 1}[self.value]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    schema_version: str = EVIDENCE_SCHEMA_VERSION
    evidence_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    tenant_id: str = Field(default=DEFAULT_TENANT_ID, min_length=1)
    doc_id: str = Field(min_length=1)
    section_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    source: str = Field(min_length=1)  # file path / url of the original document
    authority: Authority
    version: str = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None   # None = still active
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> "Evidence":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to is earlier than effective_from")
        return self

    def is_active_on(self, day: date) -> bool:
        """True if this evidence is in force on `day` (end date inclusive)."""
        if day < self.effective_from:
            return False
        return self.effective_to is None or day <= self.effective_to