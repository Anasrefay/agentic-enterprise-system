"""Text-only routing policy for read-only queries.

Unlike the rule-based policy, this module does not receive a caller-supplied
task category or risk level. It infers both from the raw request text by
looking at its length, keywords and read/write intent, then delegates the final
model choice to :func:`routing.routing_rules.make_route_decision` so that the
existing safety rules still win (high/critical risk is always escalated).

The plain ``query`` category is deliberately conservative: it is only assigned
to a low-risk request that actually looks like a read-style question. Unknown
imperative text falls back to at least medium risk instead of being treated as
a harmless lookup.
"""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from routing.route_decision import RouteDecision
from routing.routing_rules import make_route_decision


SHORT_TEXT_CHARS = 160
LONG_TEXT_CHARS = 600
SHORT_TEXT_WORDS = 28
LONG_TEXT_WORDS = 100

# Irregular or awkward inflections that the generic suffix rules cannot infer.
_IRREGULAR_FORMS: dict[str, tuple[str, ...]] = {
    "pay": ("pays", "paid", "paying"),
    "send": ("sends", "sent", "sending"),
    "set": ("sets", "setting"),
    "reset": ("resets", "resetting"),
    "cancel": ("cancels", "canceled", "cancelled", "canceling", "cancelling"),
    "commit": ("commits", "committed", "committing"),
    "transfer": ("transfers", "transferred", "transferring"),
    "register": ("registers", "registered", "registering"),
    "subscribe": ("subscribes", "subscribed", "subscribing"),
    "unsubscribe": ("unsubscribes", "unsubscribed", "unsubscribing"),
    "post": ("posts", "posted", "posting"),
    "log": ("logs", "logged", "logging"),
    "change": ("changes", "changed", "changing"),
    "issue": ("issues", "issued", "issuing"),
    "correct": ("corrects", "corrected", "correcting"),
    "error": ("errors",),
    "freeze": ("freezes", "froze", "frozen", "freezing"),
    "unfreeze": ("unfreezes", "unfroze", "unfrozen", "unfreezing"),
    "drop": ("drops", "dropped", "dropping"),
    "overwrite": ("overwrites", "overwrote", "overwritten", "overwriting"),
    "withdraw": ("withdraws", "withdrew", "withdrawn", "withdrawing"),
    "ban": ("bans", "banned", "banning"),
    "shut down": ("shut down", "shuts down", "shutting down"),
    "shutdown": ("shutdowns", "shut down", "shutting down"),
}


def _keyword_forms(keyword: str) -> tuple[str, ...]:
    """Return common inflections for a canonical keyword."""
    forms = {keyword}

    if keyword in _IRREGULAR_FORMS:
        forms.update(_IRREGULAR_FORMS[keyword])
    elif " " in keyword:
        forms.add(f"{keyword}s")
    elif keyword.endswith("e"):
        forms.update((f"{keyword}s", f"{keyword}d", f"{keyword[:-1]}ing"))
    else:
        forms.update((f"{keyword}s", f"{keyword}ed", f"{keyword}ing"))

    return tuple(sorted(forms, key=lambda form: (-len(form), form)))


@lru_cache(maxsize=None)
def _keyword_regex(keyword: str) -> re.Pattern[str]:
    forms = "|".join(re.escape(form) for form in _keyword_forms(keyword))
    return re.compile(rf"\b(?:{forms})\b", re.IGNORECASE)


# Verbs that directly change enterprise state.
_DIRECT_WRITE_VERBS = (
    "approve",
    "archive",
    "assign",
    "authorize",
    "ban",
    "block",
    "cancel",
    "charge",
    "close",
    "commit",
    "create order",
    "credit",
    "deactivate",
    "debit",
    "delete",
    "deposit",
    "deploy",
    "destroy",
    "disable",
    "drop",
    "enable",
    "erase",
    "escalate",
    "execute",
    "export",
    "freeze",
    "grant",
    "import",
    "invite",
    "lock",
    "merge",
    "modify",
    "move",
    "overwrite",
    "pay",
    "place order",
    "post",
    "publish",
    "purge",
    "refund",
    "register",
    "remove",
    "rename",
    "reopen",
    "reset",
    "restore",
    "revoke",
    "reverse",
    "send",
    "shut down",
    "shutdown",
    "submit",
    "subscribe",
    "suspend",
    "sync",
    "terminate",
    "transfer",
    "truncate",
    "unblock",
    "unfreeze",
    "uninstall",
    "unlock",
    "unsubscribe",
    "update",
    "upload",
    "void",
    "withdraw",
    "wire",
    "wipe",
)

# Verbs that only imply a write when they act on a managed object.
_OBJECT_WRITE_VERBS = ("create", "add", "set", "place")

# Ambiguous words are safe in a read question (e.g. "What is the issue?").
# They only count as writes in an explicit "<verb> <managed object>" phrase
# such as "issue a refund" or "change the order".
_AMBIGUOUS_ACTION_WORDS = ("issue", "change", "correct", "log", "error")
_MANAGED_OBJECTS = (
    "account",
    "alert",
    "entry",
    "error",
    "event",
    "file",
    "incident",
    "invoice",
    "log",
    "order",
    "payment",
    "record",
    "refund",
    "ticket",
    "transaction",
    "user",
)

# Destructive or money-moving actions escalate on their own and become critical
# when they touch money or a sensitive data object.
_DESTRUCTIVE_FINANCIAL_VERBS = (
    "wire",
    "withdraw",
    "transfer",
    "wipe",
    "drop",
    "truncate",
    "purge",
    "erase",
    "destroy",
    "charge",
    "debit",
    "void",
    "reverse",
)

_SENSITIVE_OBJECTS = (
    "database",
    "table",
    "backup",
    "ledger",
    "card",
    "payment",
    "account",
    "credentials",
    "password",
)

_MONEY_AMOUNT_RE = re.compile(
    r"\$\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b(?:usd|eur|gbp|dollars?|euros?|pounds?)\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s*(?:usd|eur|gbp|dollars?|euros?|pounds?)\b",
    re.IGNORECASE,
)

# In read-style questions these noun phrases describe a concept, not an action.
_INFORMATIONAL_WRITE_PHRASES: dict[str, tuple[str, ...]] = {
    "wire transfer": ("wire", "transfer"),
    "refund policy": ("refund",),
    "payment terms": ("pay",),
}

_ACTIONS = "|".join(
    re.escape(form)
    for word in _AMBIGUOUS_ACTION_WORDS
    for form in _keyword_forms(word)
)
_OBJECTS = "|".join(
    re.escape(form) for word in _MANAGED_OBJECTS for form in _keyword_forms(word)
)
_AMBIGUOUS_ACTION_RE = re.compile(
    rf"\b(?:{_ACTIONS})"
    r"\s+(?:(?:a|an|the|this|that|my|our|its)\s+)?"
    rf"(?:{_OBJECTS})\b",
    re.IGNORECASE,
)

_CRITICAL_KEYWORDS = (
    "payment request",
    "process payment",
    "duplicate payment",
    "grant admin",
    "refund",
    "approve",
    "authorize",
    "reset password",
    "revoke access",
    "transfer",
    "delete",
    "fraud",
    "breach",
    "unauthorized access",
)

_HIGH_RISK_KEYWORDS = (
    "security",
    "privacy",
    "unauthorized",
    "data loss",
    "incident",
    "timeout",
    "failed",
    "failure",
    "unavailable",
    "duplicate",
    "invoice",
)

# Checked in order: the first matching category wins.
_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("verification", (
        "verify", "verification", "confirm", "validate", "inspect",
        "audit", "evidence", "accurate",
    )),
    ("recovery", (
        "recover", "recovery", "retry", "fallback", "timed out", "timeout",
        "failed", "failure", "unavailable", "blocked", "empty result",
    )),
    ("risk_assessment", (
        "risk", "mitigation", "threat", "security", "privacy",
        "unauthorized", "compliance", "data loss", "mitigate",
    )),
    ("planning", (
        "plan", "planning", "schedule", "steps", "arrange", "dependency",
        "dependencies", "workflow", "order of", "timeline",
    )),
    ("analysis", (
        "calculate", "compute", "percentage", "profit", "margin",
        "difference", "formula", "net benefit", "compare", "average",
    )),
    ("query", (
        "what", "why", "how", "when", "where", "who", "which", "list",
        "explain", "describe", "summarize", "show", "find", "tell",
        "identify", "status",
    )),
)

# Single source of truth for read-style detection. The supervisor imports this
# regex so its query pattern cannot diverge from the analyzer.
READ_STYLE_PREFIXES = (
    "what", "why", "how", "when", "where", "who", "which", "compare",
    "list", "show", "explain", "describe", "summarize", "find", "tell",
    "identify",
)
READ_STYLE_RE = re.compile(
    r"^(?:" + "|".join(READ_STYLE_PREFIXES) + r")\b"
    r"|^\s*query\s*:"
    r"|\?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class QueryAnalysis:
    """What the text-only policy was able to infer from a raw request."""

    char_length: int
    word_count: int
    intent: str
    category: str
    risk_level: str
    matched_keywords: tuple[str, ...]


def _keywords_in(text: str, keywords: tuple[str, ...]) -> tuple[str, ...]:
    """Return canonical keywords that occur in ``text`` in any common form."""
    return tuple(
        keyword
        for keyword in keywords
        if _keyword_regex(keyword).search(text)
    )


def is_read_style(text: str) -> bool:
    """True only for explicit questions and read-style request words."""
    return bool(READ_STYLE_RE.search(text))


def analyze_text(text: str) -> QueryAnalysis:
    """Infer intent, category and risk from raw request text only.

    No caller-supplied metadata is consulted. Long requests are treated as
    more complex (medium risk); action wording and sensitive topics escalate
    further so the shared routing policy can enforce human approval.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Request text must be a non-empty string.")

    normalized = " ".join(text.split()).lower()
    char_length = len(text.strip())
    word_count = len(normalized.split()) if normalized else 0
    read_style = is_read_style(normalized)
    suppressed_verbs: set[str] = set()
    if read_style:
        for phrase, informational_verbs in _INFORMATIONAL_WRITE_PHRASES.items():
            if _keyword_regex(phrase).search(normalized):
                suppressed_verbs.update(informational_verbs)

    direct_writes = tuple(
        verb for verb in _keywords_in(normalized, _DIRECT_WRITE_VERBS)
        if verb not in suppressed_verbs
    )
    object_writes = _keywords_in(normalized, _OBJECT_WRITE_VERBS)
    managed_objects = _keywords_in(normalized, _MANAGED_OBJECTS)
    ambiguous_writes = (
        tuple(
            word
            for word in _AMBIGUOUS_ACTION_WORDS
            if _keyword_regex(word).search(normalized)
        )
        if _AMBIGUOUS_ACTION_RE.search(normalized)
        else ()
    )
    has_write_intent = bool(
        direct_writes
        or (object_writes and managed_objects)
        or ambiguous_writes
    )

    destructive_financial = tuple(
        verb for verb in _keywords_in(normalized, _DESTRUCTIVE_FINANCIAL_VERBS)
        if verb not in suppressed_verbs
    )
    sensitive_objects = _keywords_in(normalized, _SENSITIVE_OBJECTS)
    money_amount = bool(_MONEY_AMOUNT_RE.search(normalized))
    critical_context = bool(money_amount or sensitive_objects)

    # "What is a wire transfer?" describes a concept; do not let the noun
    # phrase inherit the critical weight of the imperative verbs.
    critical = tuple(
        word for word in _keywords_in(normalized, _CRITICAL_KEYWORDS)
        if word not in suppressed_verbs
    )
    high_risk = tuple(
        word for word in _keywords_in(normalized, _HIGH_RISK_KEYWORDS)
        if word not in suppressed_verbs
    )

    category = "business_research"
    matched_category_keywords: tuple[str, ...] = ()
    for candidate, keywords in _CATEGORY_KEYWORDS:
        matches = _keywords_in(normalized, keywords)
        if matches:
            category = candidate
            matched_category_keywords = matches
            break

    # A keyword such as "status" is not enough on its own: without question
    # wording, the request is not a plain read-only query.
    if category == "query" and not read_style:
        category = "business_research"
        matched_category_keywords = ()

    all_keywords = tuple(dict.fromkeys(
        matched_category_keywords
        + direct_writes
        + object_writes
        + managed_objects
        + ambiguous_writes
        + destructive_financial
        + sensitive_objects
        + critical
        + high_risk
    ))

    # Managed objects alone are not evidence of a harmless read request.
    # "Lock the account." mentions an object but is still an imperative write.
    fallback_keywords = tuple(dict.fromkeys(
        matched_category_keywords
        + direct_writes
        + object_writes
        + ambiguous_writes
        + critical
        + high_risk
    ))

    if critical or (destructive_financial and critical_context):
        risk_level = "critical"
    elif (
        has_write_intent
        or high_risk
        or (not read_style and critical_context)
    ):
        risk_level = "high"
    elif char_length >= LONG_TEXT_CHARS or word_count >= LONG_TEXT_WORDS:
        risk_level = "medium"
    elif not read_style and not fallback_keywords:
        # Fail-safe: do not guess "low query" for imperative text we do not
        # positively recognize as a read question.
        risk_level = "medium"
    else:
        risk_level = "low"

    # A low-risk read-style request is a query even if it mentions analysis or
    # planning terms. Higher risk decisions above still take precedence.
    if read_style and risk_level == "low":
        category = "query"

    return QueryAnalysis(
        char_length=char_length,
        word_count=word_count,
        intent="write" if has_write_intent else "read",
        category=category,
        risk_level=risk_level,
        matched_keywords=all_keywords,
    )


def make_query_only_route_decision(task_id: str, text: str) -> RouteDecision:
    """Build a routing decision from raw text via the query-only policy."""
    analysis = analyze_text(text)

    decision = make_route_decision(
        task_id=task_id,
        task_category=analysis.category,
        risk_level=analysis.risk_level,
    )

    keyword_summary = ", ".join(analysis.matched_keywords) or "none"
    reason = (
        f"Query-only text analysis ({analysis.char_length} chars, "
        f"{analysis.word_count} words, {analysis.intent} intent, "
        f"keywords: {keyword_summary}) inferred category "
        f"'{analysis.category}' and risk '{analysis.risk_level}'. "
        f"{decision.reason}"
    )

    return replace(
        decision,
        reason=reason,
        policy_version="query-only-1.0",
    )
