from datetime import date
from enum import Enum
from typing import Callable, Iterable

from pydantic import BaseModel, ConfigDict, Field

from knowledge.evidence import Evidence
from knowledge.fact import FactRecord, FactSource

LEDGER_SCHEMA_VERSION = "1.0"

SOURCE_RANK = {FactSource.RECORD: 3, FactSource.EVIDENCE: 2, FactSource.STEP: 1}


class LedgerError(ValueError):
    pass


class ProvenanceError(LedgerError):
    pass


class DependencyError(LedgerError):
    pass


class AuthorityError(LedgerError):
    pass


class FactStatus(str, Enum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"


class LedgerEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = LEDGER_SCHEMA_VERSION
    fact: FactRecord
    version: int = Field(ge=1)
    status: FactStatus = FactStatus.ACTIVE
    valid_until: date | None = None
    reason: str | None = None


def fact_from_evidence(
    evidence: Evidence, claim: str, confidence: float = 1.0,
    fact_id: str | None = None, depends_on: Iterable[str] = (),
) -> tuple[FactRecord, date | None]:
    fact = FactRecord(
        fact_id=fact_id or f"fact:{evidence.evidence_id}",
        tenant_id=evidence.tenant_id,
        claim=claim,
        source_type=FactSource.EVIDENCE,
        source_ref=evidence.evidence_id,
        confidence=confidence,
        depends_on=tuple(depends_on),
    )
    return fact, evidence.effective_to


class FactLedger:
    def __init__(self, evidence_exists: Callable[[str], bool] | None = None):
        self._entries: dict[str, list[LedgerEntry]] = {}
        self._evidence_exists = evidence_exists


    def history(self, fact_id: str) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries.get(fact_id, ()))

    def entry(self, fact_id: str) -> LedgerEntry | None:
        versions = self._entries.get(fact_id)
        return versions[-1] if versions else None

    def get(self, fact_id: str) -> FactRecord | None:
        entry = self.entry(fact_id)
        return entry.fact if entry and entry.status is FactStatus.ACTIVE else None

    def active(self, tenant_id: str | None = None) -> list[LedgerEntry]:
        found = [
            versions[-1] for versions in self._entries.values()
            if versions[-1].status is FactStatus.ACTIVE
            and (tenant_id is None or versions[-1].fact.tenant_id == tenant_id)
        ]
        return sorted(found, key=lambda e: e.fact.fact_id)

    def dependents(self, fact_id: str) -> list[str]:
        found, queue = [], [fact_id]
        while queue:
            current = queue.pop()
            for entry in self.active():
                other = entry.fact.fact_id
                if current in entry.fact.depends_on and other not in found:
                    found.append(other)
                    queue.append(other)
        return sorted(found)


    def add(self, fact: FactRecord, valid_until: date | None = None) -> LedgerEntry:
        current = self.entry(fact.fact_id)
        if current is not None and current.status is FactStatus.ACTIVE:
            raise LedgerError(f"fact '{fact.fact_id}' is already active; use revise()")
        self._check_provenance(fact)
        self._check_dependencies(fact)
        if current is not None:
            self._check_authority(current.fact, fact)
        return self._append(fact, valid_until)

    def revise(self, fact: FactRecord, valid_until: date | None = None) -> LedgerEntry:
        current = self.entry(fact.fact_id)
        if current is None:
            raise LedgerError(f"cannot revise '{fact.fact_id}': it does not exist")
        if current.fact.tenant_id != fact.tenant_id:
            raise LedgerError(f"fact '{fact.fact_id}' cannot change tenant")
        self._check_provenance(fact)
        self._check_dependencies(fact)
        self._check_authority(current.fact, fact)
        if current.status is FactStatus.ACTIVE:
            self._replace_last(current, status=FactStatus.SUPERSEDED,
                               reason=f"replaced by version {current.version + 1}")
        self._cascade(fact.fact_id, f"'{fact.fact_id}' was revised")
        return self._append(fact, valid_until)

    def invalidate(self, fact_id: str, reason: str) -> list[str]:
        current = self.entry(fact_id)
        if current is None:
            raise LedgerError(f"unknown fact '{fact_id}'")
        changed = []
        if current.status is FactStatus.ACTIVE:
            self._replace_last(current, status=FactStatus.INVALIDATED, reason=reason)
            changed.append(fact_id)
        changed += self._cascade(fact_id, f"'{fact_id}' was invalidated: {reason}")
        return changed

    def expire(self, as_of: date) -> list[str]:
        changed = []
        for fact_id in sorted(self._entries):
            current = self._entries[fact_id][-1]
            if (current.status is FactStatus.ACTIVE and current.valid_until is not None
                    and current.valid_until < as_of):
                self._replace_last(current, status=FactStatus.EXPIRED,
                                   reason=f"valid_until {current.valid_until} has passed")
                changed.append(fact_id)
                changed += self._cascade(fact_id, f"'{fact_id}' expired")
        return changed


    def _append(self, fact: FactRecord, valid_until: date | None) -> LedgerEntry:
        versions = self._entries.setdefault(fact.fact_id, [])
        entry = LedgerEntry(fact=fact, version=len(versions) + 1, valid_until=valid_until)
        versions.append(entry)
        return entry

    def _replace_last(self, entry: LedgerEntry, **changes) -> None:
        self._entries[entry.fact.fact_id][-1] = entry.model_copy(update=changes)

    def _cascade(self, fact_id: str, reason: str) -> list[str]:
        changed = []
        for other in self.dependents(fact_id):
            self._replace_last(self.entry(other), status=FactStatus.INVALIDATED, reason=reason)
            changed.append(other)
        return changed

    def _check_provenance(self, fact: FactRecord) -> None:
        ref = fact.source_ref
        if fact.source_type is FactSource.EVIDENCE:
            if ref.count(":") < 2:
                raise ProvenanceError(
                    f"fact '{fact.fact_id}': evidence source_ref '{ref}' must look like doc_id:version:section_id"
                )
            if self._evidence_exists is not None and not self._evidence_exists(ref):
                raise ProvenanceError(f"fact '{fact.fact_id}': unknown evidence '{ref}'")
        elif fact.source_type is FactSource.RECORD:
            table, _, row = ref.partition(":")
            if not table or not row:
                raise ProvenanceError(
                    f"fact '{fact.fact_id}': record source_ref '{ref}' must look like table:id"
                )

    def _check_dependencies(self, fact: FactRecord) -> None:
        for dep in fact.depends_on:
            other = self.entry(dep)
            if other is None:
                raise DependencyError(f"fact '{fact.fact_id}' depends on unknown fact '{dep}'")
            if other.status is not FactStatus.ACTIVE:
                raise DependencyError(
                    f"fact '{fact.fact_id}' depends on '{dep}', which is {other.status.value}"
                )
            if other.fact.tenant_id != fact.tenant_id:
                raise DependencyError(f"fact '{fact.fact_id}' depends on another tenant's fact '{dep}'")

    @staticmethod
    def _check_authority(old: FactRecord, new: FactRecord) -> None:
        if SOURCE_RANK[new.source_type] < SOURCE_RANK[old.source_type]:
            raise AuthorityError(
                f"fact '{new.fact_id}': a {new.source_type.value} cannot replace a "
                f"{old.source_type.value}; authoritative records outrank summaries"
            )