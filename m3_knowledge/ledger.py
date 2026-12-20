"""M3 - Fact ledger: the shared, versioned memory of one workflow run.

Every step's facts (from M4 database records or M3 policy evidence) are
recorded here by the orchestrator (M1). Agents never edit it directly.

Rules:
  * Each fact key has versions. A new value supersedes the old one.
  * Facts can depend on other facts. When a fact changes, everything that
    depends on it is invalidated (e.g. a revised quantity invalidates the quote).
  * Generated text cannot overwrite business truth: a non-authoritative fact
    can never replace an authoritative one.
  * `packet(role)` gives each specialist only the facts it needs.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from common.contracts import Fact

# Which fact prefixes each role may see in its context packet.
ROLE_VIEW = {
    "support": ("request.", "order.", "refund.", "policy.", "quote."),
    "sales": ("request.", "customer.", "product.", "stock.", "quote.", "policy."),
    "operations": ("request.", "order.", "stock.", "demand.", "purchase.", "plan.", "policy."),
    "finance": ("request.", "order.", "refund.", "quote.", "spend.", "purchase.", "plan.", "policy."),
}


class LedgerError(ValueError):
    pass


class LedgerEntry(BaseModel):
    key: str
    value: Any
    source: str
    authoritative: bool
    version: int
    status: Literal["active", "superseded", "invalidated"] = "active"
    depends_on: list[str] = Field(default_factory=list)
    step_id: str | None = None
    note: str | None = None


class FactLedger(BaseModel):
    entries: dict[str, list[LedgerEntry]] = Field(default_factory=dict)  # key -> versions

    def get(self, key: str) -> Any:
        current = self.current(key)
        return current.value if current and current.status == "active" else None

    def current(self, key: str) -> LedgerEntry | None:
        versions = self.entries.get(key)
        return versions[-1] if versions else None

    def record(self, fact: Fact, step_id: str | None = None,
               depends_on: list[str] | None = None) -> list[str]:
        """Add or revise a fact. Returns the keys invalidated by the change."""
        old = self.current(fact.key)
        if old and old.status == "active" and old.value == fact.value:
            return []  # same value: nothing changes
        if old and old.authoritative and not fact.authoritative:
            raise LedgerError(f"'{fact.key}': generated text cannot replace a database record")
        versions = self.entries.setdefault(fact.key, [])
        if old and old.status == "active":
            versions[-1] = old.model_copy(update={"status": "superseded"})
        versions.append(LedgerEntry(key=fact.key, value=fact.value, source=fact.source,
                                    authoritative=fact.authoritative, version=len(versions) + 1,
                                    depends_on=depends_on or [], step_id=step_id))
        return self._invalidate_dependents(fact.key) if old else []

    def _invalidate_dependents(self, key: str) -> list[str]:
        invalidated, queue = [], [key]
        while queue:
            changed = queue.pop()
            for k, versions in self.entries.items():
                e = versions[-1]
                if e.status == "active" and changed in e.depends_on:
                    versions[-1] = e.model_copy(update={"status": "invalidated",
                                                        "note": f"'{changed}' changed"})
                    invalidated.append(k)
                    queue.append(k)
        return sorted(invalidated)

    def packet(self, role: str) -> dict[str, Any]:
        """Only the active facts this role needs (selective context, not a transcript)."""
        prefixes = ROLE_VIEW[role]
        return {k: v[-1].value for k, v in sorted(self.entries.items())
                if v[-1].status == "active" and k.startswith(prefixes)}
