
import os
import random
import threading
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

import yaml
from dotenv import load_dotenv

from routing.provider_errors import (
    INVALID_KEY,
    INVALID_REQUEST,
    NETWORK_FAILURE,
    PROVIDER_OUTAGE,
    QUOTA_EXHAUSTED,
    RATE_LIMIT,
    TIMEOUT,
    classify_error,
    extract_http_status,
    extract_retry_after,
    is_infrastructure,
)

try:
    from litellm import completion
except ImportError:  # model calls still require LiteLLM; routing tests do not
    completion = None

MAX_RETRIES = 2
INITIAL_BACKOFF_SECONDS = 1
DEFAULT_COOLDOWN_SECONDS = 60.0
INVALID_KEY_COOLDOWN_SECONDS = 3600.0
# Phase A 429 policy: retry the SAME key a bounded number of times,
# respecting Retry-After, before rotating. A Retry-After longer than the
# cap means the key is effectively exhausted for now: park it and rotate.
RATE_LIMIT_SAME_KEY_RETRIES = 2
RATE_LIMIT_MAX_WAIT_SECONDS = 120.0
ALL_KEYS_MAX_WAIT_SECONDS = 30.0
QUOTA_COOLDOWN_MINIMUM_SECONDS = 3600.0

# Load API keys from the project's .env file
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Load model settings from models.yaml
CONFIG_PATH = PROJECT_ROOT / "configs" / "models.yaml"

with open(CONFIG_PATH, "r", encoding="utf-8") as file:
    MODEL_CONFIG = yaml.safe_load(file)


class ProviderUnavailableError(RuntimeError):
    """All usable keys/attempts for a provider are exhausted (infrastructure)."""

    def __init__(self, message, *, provider="", failure_category="",
                 http_status=None, retry_count=0):
        super().__init__(message)
        self.provider = provider
        self.failure_category = failure_category
        self.http_status = http_status
        self.retry_count = retry_count


@dataclass
class ModelResponse:
    content: str
    requested_model: str
    resolved_model: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    latency_ms: float
    cost_usd: Optional[float]
    provider: str = ""
    cached_tokens: int = 0
    cost_status: str = "unavailable"  # measured | estimated | unavailable
    pricing_source: str = ""
    retry_count: int = 0
    key_label: str = ""  # e.g. "openrouter#2" -- index only, never the key


# Provider -> environment variable names, in preference order. Keys are loaded
# from the environment only; nothing here hardcodes or prints a key value.
PROVIDER_ENV_VARS: dict[str, tuple[str, ...]] = {
    "openrouter": (
        "OPENROUTER_API_KEY", "OPENROUTER_API_KEY_2",
        "OPENROUTER_API_KEY_3", "OPENROUTER_API_KEY_4",
    ),
    "groq": (
        "GROQ_API_KEY", "GROQ_API_KEY_1", "GROQ_API_KEY_2",
        "GROQ_API_KEY_3", "GROQ_API_KEY_4",
    ),
    "gemini": (
        "GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2",
        "GEMINI_API_KEY_3", "GEMINI_API_KEY_4",
    ),
}


def discover_key_counts(env: dict | None = None) -> dict[str, int]:
    """Configured key counts per provider (counts only, never values)."""
    source = os.environ if env is None else env
    counts: dict[str, int] = {}
    for provider, names in PROVIDER_ENV_VARS.items():
        counts[provider] = sum(1 for name in names if (source.get(name) or "").strip())
    return counts


def _provider_for_model(model_alias: str, model_name: str) -> str:
    entry = (MODEL_CONFIG.get("models") or {}).get(model_alias) or {}
    provider = str(entry.get("provider") or "").strip().lower()
    if provider:
        return provider
    prefix = model_name.split("/", 1)[0].strip().lower() if "/" in model_name else ""
    return prefix or "openrouter"


def _redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


class _KeyLease:
    __slots__ = ("provider", "index", "key")

    def __init__(self, provider: str, index: int, key: str):
        self.provider = provider
        self.index = index
        self.key = key

    @property
    def label(self) -> str:
        return f"{self.provider}#{self.index + 1}"


class ProviderKeyPool:
    """Thread-safe per-provider key pool with cooldowns.

    Pools are strictly per provider: a lease for ``openrouter`` can only ever
    be an OpenRouter key. Rate-limited/quota-exhausted keys cool down for the
    provider's Retry-After (or a default); invalid keys are parked for the
    process lifetime. ``repr`` never contains key material.
    """

    def __init__(self, keys_by_provider: dict[str, list[str]] | None = None,
                 *, clock=time.monotonic,
                 default_cooldown: float = DEFAULT_COOLDOWN_SECONDS):
        self._clock = clock
        self._default_cooldown = default_cooldown
        self._lock = threading.Lock()
        self._keys: dict[str, list[str]] = {}
        self._cooldown_until: dict[str, dict[int, float]] = {}
        self._cursor: dict[str, int] = {}
        source = keys_by_provider
        if source is None:
            source = {
                provider: [os.environ[name] for name in names
                           if (os.environ.get(name) or "").strip()]
                for provider, names in PROVIDER_ENV_VARS.items()
            }
        for provider, keys in source.items():
            cleaned = [k for k in keys if (k or "").strip()]
            if cleaned:
                self._keys[provider] = cleaned
                self._cooldown_until[provider] = {}
                self._cursor[provider] = 0

    def __repr__(self) -> str:  # safe: labels and counts only
        summary = {p: len(keys) for p, keys in self._keys.items()}
        return f"ProviderKeyPool(providers={summary})"

    def providers(self) -> list[str]:
        with self._lock:
            return sorted(self._keys)

    def key_count(self, provider: str) -> int:
        with self._lock:
            return len(self._keys.get(provider, []))

    def acquire(self, provider: str) -> _KeyLease:
        provider = provider.lower()
        with self._lock:
            keys = self._keys.get(provider)
            if not keys:
                raise ProviderUnavailableError(
                    f"No API key configured for provider '{provider}'.",
                    provider=provider, failure_category=INVALID_KEY,
                )
            now = self._clock()
            start = self._cursor[provider]
            for offset in range(len(keys)):
                index = (start + offset) % len(keys)
                if self._cooldown_until[provider].get(index, 0.0) <= now:
                    self._cursor[provider] = (index + 1) % len(keys)
                    return _KeyLease(provider, index, keys[index])
            raise ProviderUnavailableError(
                f"All {len(keys)} API key(s) for provider '{provider}' are "
                "currently cooling down after rate-limit/quota responses.",
                provider=provider, failure_category=RATE_LIMIT,
            )

    def report_rate_limited(self, lease: _KeyLease, retry_after: float | None,
                            *, minimum: float = 5.0) -> None:
        cooldown = max(minimum, retry_after if retry_after is not None
                       else self._default_cooldown)
        with self._lock:
            self._cooldown_until[lease.provider][lease.index] = \
                self._clock() + cooldown

    def report_invalid(self, lease: _KeyLease) -> None:
        with self._lock:
            self._cooldown_until[lease.provider][lease.index] = \
                self._clock() + INVALID_KEY_COOLDOWN_SECONDS

    def report_success(self, lease: _KeyLease) -> None:
        with self._lock:
            self._cooldown_until[lease.provider].pop(lease.index, None)

    def seconds_until_available(self, provider: str) -> float | None:
        """Seconds until the earliest key cooldown expires, or None."""
        provider = provider.lower()
        with self._lock:
            keys = self._keys.get(provider)
            if not keys:
                return None
            now = self._clock()
            expiries = [
                self._cooldown_until[provider].get(i, 0.0) for i in range(len(keys))
            ]
            earliest = min(expiries)
            return max(0.0, earliest - now) if earliest > now else 0.0

    def redact(self, provider: str, text: str) -> str:
        with self._lock:
            secrets = list(self._keys.get(provider, []))
        return _redact(text, secrets)


_default_pool: ProviderKeyPool | None = None
_default_pool_lock = threading.Lock()


def default_key_pool() -> ProviderKeyPool:
    global _default_pool
    if _default_pool is None:
        with _default_pool_lock:
            if _default_pool is None:
                _default_pool = ProviderKeyPool()
    return _default_pool


def is_retryable_error(error: Exception) -> bool:
    category = classify_error(error)
    return category in {RATE_LIMIT, QUOTA_EXHAUSTED, PROVIDER_OUTAGE,
                        NETWORK_FAILURE, TIMEOUT}


def _usage_value(usage, *names) -> int:
    for name in names:
        value = getattr(usage, name, None) if usage is not None else None
        if value is None and isinstance(usage, dict):
            value = usage.get(name)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0
    return 0


def _cached_tokens(usage) -> int:
    for holder_name in ("prompt_tokens_details", "input_tokens_details"):
        holder = getattr(usage, holder_name, None)
        if holder is None and isinstance(usage, dict):
            holder = usage.get(holder_name)
        if holder is not None:
            value = _usage_value(holder, "cached_tokens")
            if value:
                return value
    return _usage_value(usage, "cache_read_input_tokens", "cached_tokens")


def call_model(
    model_alias: str,
    user_prompt: str,
    system_prompt: str = "You are a helpful assistant.",
    temperature: Optional[float] = None,
    *,
    key_pool: ProviderKeyPool | None = None,
    sleep_fn=time.sleep,
    jitter_fn=random.uniform,
    max_cooldown_wait_s: float = ALL_KEYS_MAX_WAIT_SECONDS,
) -> ModelResponse:
    """Call one configured model, rotating keys within its provider only.

    Rate limit / quota / invalid key -> park that key and retry the *same*
    model with the next key of the same provider (candidate identity is
    preserved). 5xx/network/timeout -> bounded exponential backoff with
    jitter, then rotation. Invalid request (400) -> never retried. If every
    key is exhausted a :class:`ProviderUnavailableError` (infrastructure
    failure) is raised instead of fabricating a result.
    """
    if model_alias not in MODEL_CONFIG["models"]:
        available = list(MODEL_CONFIG["models"].keys())
        raise ValueError(
            f"Unknown model alias: {model_alias}. "
            f"Available models: {available}"
        )

    model_name = MODEL_CONFIG["models"][model_alias]["model"]
    provider = _provider_for_model(model_alias, model_name)

    if completion is None:
        raise RuntimeError(
            "LiteLLM is required for model calls. "
            "Install the dependencies listed in requirements.txt."
        )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    request_options: dict = {}
    if temperature is not None:
        request_options["temperature"] = temperature

    pool = key_pool or default_key_pool()
    n_keys = pool.key_count(provider)
    max_total_attempts = (
        n_keys * (1 + RATE_LIMIT_SAME_KEY_RETRIES) + MAX_RETRIES + 1
    )
    start_time = time.perf_counter()

    response = None
    lease: _KeyLease | None = None
    attempt = 0
    server_attempts_on_key = 0
    rate_limit_attempts_on_key = 0
    waited_for_cooldown = False
    last_category = PROVIDER_OUTAGE
    last_status: int | None = None

    while attempt < max_total_attempts:
        if lease is None:
            try:
                lease = pool.acquire(provider)
            except ProviderUnavailableError as acquire_error:
                wait = pool.seconds_until_available(provider)
                if (
                    wait is not None
                    and 0 < wait <= max_cooldown_wait_s
                    and not waited_for_cooldown
                ):
                    waited_for_cooldown = True
                    sleep_fn(wait + jitter_fn(0, min(1.0, wait * 0.1)))
                    continue
                raise ProviderUnavailableError(
                    str(acquire_error),
                    provider=provider,
                    failure_category=acquire_error.failure_category or last_category,
                    http_status=last_status,
                    retry_count=max(0, attempt - 1),
                ) from None
            server_attempts_on_key = 0
            rate_limit_attempts_on_key = 0
            waited_for_cooldown = False
        attempt += 1
        try:
            response = completion(
                model=model_name,
                messages=messages,
                api_key=lease.key,
                **request_options,
            )
            break
        except Exception as error:  # noqa: BLE001 - classified below
            category = classify_error(error)
            last_category = category
            last_status = extract_http_status(error)
            safe_error = pool.redact(provider, str(error))

            if category == INVALID_REQUEST:
                raise RuntimeError(
                    f"Model call failed for '{model_alias}' ({model_name}): "
                    f"invalid request (not retried): {safe_error}"
                ) from None

            if category == INVALID_KEY:
                pool.report_invalid(lease)
                lease = None  # rotate to next key of same provider
                if attempt >= max_total_attempts:
                    break
                continue

            if category == QUOTA_EXHAUSTED:
                # Quota/credits for this key are known exhausted: park it
                # for a long cooldown and rotate within the same provider.
                pool.report_rate_limited(
                    lease, extract_retry_after(error),
                    minimum=QUOTA_COOLDOWN_MINIMUM_SECONDS,
                )
                lease = None
                if attempt >= max_total_attempts:
                    break
                continue

            if category == RATE_LIMIT:
                retry_after = extract_retry_after(error)
                rate_limit_attempts_on_key += 1
                long_reset = (
                    retry_after is not None
                    and retry_after > RATE_LIMIT_MAX_WAIT_SECONDS
                )
                if (
                    not long_reset
                    and rate_limit_attempts_on_key <= RATE_LIMIT_SAME_KEY_RETRIES
                    and attempt < max_total_attempts
                ):
                    # Bounded same-key retry, respecting Retry-After.
                    if retry_after is not None:
                        wait = retry_after
                    else:
                        wait = INITIAL_BACKOFF_SECONDS * (
                            2 ** (rate_limit_attempts_on_key - 1))
                    wait += jitter_fn(0, min(1.0, wait * 0.25))
                    print(
                        f"Rate limit via {lease.label}. Retrying same key "
                        f"in {wait:.2f} seconds..."
                    )
                    sleep_fn(wait)
                    continue  # same lease, same model, same provider
                # Same-key retries exhausted (or reset is far away): park
                # this key and rotate within the same provider.
                pool.report_rate_limited(lease, retry_after)
                lease = None
                if attempt >= max_total_attempts:
                    break
                continue

            if category in {PROVIDER_OUTAGE, NETWORK_FAILURE, TIMEOUT}:
                server_attempts_on_key += 1
                if is_infrastructure(category) and attempt < max_total_attempts:
                    wait = INITIAL_BACKOFF_SECONDS * (2 ** (server_attempts_on_key - 1))
                    wait += jitter_fn(0, min(1.0, wait * 0.25))
                    print(
                        f"Temporary error ({category}) via {lease.label}. "
                        f"Retrying in {wait:.2f} seconds..."
                    )
                    sleep_fn(wait)
                    if server_attempts_on_key > MAX_RETRIES:
                        # Rotate once within the same provider rather than
                        # hammering a struggling key, then keep bounding.
                        pool.report_rate_limited(lease, None, minimum=5.0)
                        lease = None
                    continue
                break

            # Genuine execution/other failure: do not mask it as rate limit.
            raise RuntimeError(
                f"Model call failed for '{model_alias}' ({model_name}): {safe_error}"
            ) from None

    if response is None:
        retry_hint = ""
        raise ProviderUnavailableError(
            f"Model call failed for '{model_alias}' ({model_name}) via provider "
            f"'{provider}': {last_category} after {attempt} attempt(s){retry_hint}. "
            "All configured keys for this provider are unavailable; resume the "
            "evaluation later instead of treating this as a model failure.",
            provider=provider,
            failure_category=last_category,
            http_status=last_status,
            retry_count=max(0, attempt - 1),
        )

    assert lease is not None
    pool.report_success(lease)
    latency_ms = (time.perf_counter() - start_time) * 1000

    content = response.choices[0].message.content or ""
    usage = getattr(response, "usage", None)
    input_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
    output_tokens = _usage_value(usage, "completion_tokens", "output_tokens")
    total_tokens = _usage_value(usage, "total_tokens") or (input_tokens + output_tokens)
    cached_tokens = _cached_tokens(usage)
    resolved_model = getattr(response, "model", None) or model_name

    hidden_params = getattr(response, "_hidden_params", {}) or {}
    cost_usd = hidden_params.get("response_cost")
    cost_status = "measured" if cost_usd is not None else "unavailable"
    pricing_source = "provider response_cost" if cost_usd is not None else ""
    if cost_usd is None and (input_tokens or output_tokens):
        from routing.pricing import estimate_cost

        estimated, source = estimate_cost(
            model_name, input_tokens, output_tokens, cached_tokens=cached_tokens,
        )
        if estimated is not None:
            cost_usd, cost_status, pricing_source = estimated, "estimated", source

    return ModelResponse(
        content=content,
        requested_model=model_name,
        resolved_model=resolved_model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        latency_ms=round(latency_ms, 2),
        cost_usd=float(cost_usd) if cost_usd is not None else None,
        provider=provider,
        cached_tokens=cached_tokens,
        cost_status=cost_status,
        pricing_source=pricing_source,
        retry_count=max(0, attempt - 1),
        key_label=lease.label,
    )
