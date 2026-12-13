"""Provider error classification shared by the adapter and supervision.

The key distinction this module encodes: an infrastructure failure (rate
limit, invalid key, quota, outage, network) says nothing about whether a
routing configuration would have performed well, so it must never become a
negative training label. Genuine execution failures (invalid tool arguments,
workflow/business-logic failures, verification failures) are real observations
and stay in the dataset.
"""

from __future__ import annotations

import re
from typing import Any

RATE_LIMIT = "rate_limit"
QUOTA_EXHAUSTED = "quota_exhausted"
INVALID_KEY = "invalid_key"
PROVIDER_OUTAGE = "provider_outage"
NETWORK_FAILURE = "network_failure"
TIMEOUT = "timeout"
MODEL_UNAVAILABLE = "model_unavailable"

INVALID_REQUEST = "invalid_request"
INVALID_TOOL_ARGUMENTS = "invalid_tool_arguments"
VERIFICATION_FAILURE = "verification_failure"
BUSINESS_LOGIC_FAILURE = "business_logic_failure"
EXECUTION_FAILURE = "execution_failure"

INFRASTRUCTURE_CATEGORIES = frozenset({
    RATE_LIMIT,
    QUOTA_EXHAUSTED,
    INVALID_KEY,
    PROVIDER_OUTAGE,
    NETWORK_FAILURE,
    TIMEOUT,
    MODEL_UNAVAILABLE,
})

EXECUTION_CATEGORIES = frozenset({
    INVALID_REQUEST,
    INVALID_TOOL_ARGUMENTS,
    VERIFICATION_FAILURE,
    BUSINESS_LOGIC_FAILURE,
    EXECUTION_FAILURE,
})


def is_infrastructure(category: str | None) -> bool:
    return bool(category) and category in INFRASTRUCTURE_CATEGORIES


def extract_http_status(error: Any) -> int | None:
    for candidate in (
        getattr(error, "status_code", None),
        getattr(getattr(error, "response", None), "status_code", None),
    ):
        if isinstance(candidate, int):
            return candidate
    match = re.search(r"\b(4\d\d|5\d\d)\b", str(error)[:2000])
    return int(match.group(1)) if match else None


def extract_retry_after(error: Any) -> float | None:
    """Seconds from a Retry-After header/attribute, if the provider sent one."""
    headers: Any = None
    for source in (error, getattr(error, "response", None)):
        headers = getattr(source, "headers", None)
        if headers:
            break
    value = None
    if headers is not None:
        try:
            value = headers.get("Retry-After") or headers.get("retry-after")
        except Exception:  # noqa: BLE001 - exotic header containers
            value = None
    if value is None:
        value = getattr(error, "retry_after", None)
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(str(value))
        if when is not None:
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except Exception:  # noqa: BLE001 - unparsable date means "no hint"
        return None
    return None


def classify_error(
    error: Any,
    *,
    error_type: str | None = None,
    message: str | None = None,
) -> str:
    """Classify one provider/Execution error into a failure category."""
    name = error_type or type(error).__name__ if error is not None else (error_type or "")
    text = (message if message is not None else str(error or "")).lower()
    blob = f"{name} {text}".lower()
    status = extract_http_status(error) if error is not None else None
    if status is None:
        match = re.search(r"\b(4\d\d|5\d\d)\b", text[:2000])
        status = int(match.group(1)) if match else None

    # Explicit execution categories first: they are genuine observations.
    if "invalid tool" in blob or "tool arguments" in blob:
        return INVALID_TOOL_ARGUMENTS
    if "verification fail" in blob or "verification_failure" in blob:
        return VERIFICATION_FAILURE
    if "business logic" in blob:
        return BUSINESS_LOGIC_FAILURE

    if status == 401 or "invalid api key" in blob or "incorrect api key" in blob \
            or "unauthorized" in blob or "invalid x-api-key" in blob:
        return INVALID_KEY
    if status == 429 or "rate limit" in blob or "rate_limit" in blob \
            or "ratelimit" in blob or "too many requests" in blob:
        return RATE_LIMIT
    if "insufficient credit" in blob or "insufficient_quota" in blob \
            or "quota exceeded" in blob or "billing" in blob or "credits" in blob and "exceed" in blob:
        return QUOTA_EXHAUSTED
    if "model not found" in blob or "no endpoints" in blob \
            or "model_unavailable" in blob or ("unavailable" in blob and "model" in blob):
        return MODEL_UNAVAILABLE
    if status == 400 or "invalid request" in blob or "bad request" in blob:
        return INVALID_REQUEST
    if name in {"timeout", "timeouterror", "asyncio.timeouterror"} \
            or status == 408 or "timed out" in blob or "timeout" in blob:
        return TIMEOUT
    if name in {"apiconnectionerror", "connectionerror", "connecterror"} \
            or "connection" in blob or "network" in blob or "dns" in blob:
        return NETWORK_FAILURE
    if (status is not None and 500 <= status < 600) \
            or "serviceunavailable" in blob or "internalservererror" in blob \
            or "server error" in blob or "provider outage" in blob or "overloaded" in blob:
        return PROVIDER_OUTAGE
    return EXECUTION_FAILURE
