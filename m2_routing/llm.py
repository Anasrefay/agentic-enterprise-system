"""M2 - Model adapter: one function, `call_model`, used for every LLM call.

Two modes, chosen automatically:
  * live    - an API key is set (OPENROUTER_API_KEY in .env or the environment):
              the request goes to the real model through LiteLLM.
  * offline - no key: LiteLLM is still called, but with `mock_response`, so no
              network is used. The mock answer is the expected answer given by
              the caller; a simulated model whose `offline_skill` is below the
              step difficulty returns a damaged answer, so verification and
              cascade can be tested without paying for API calls.
Force a mode with LLM_MODE=live or LLM_MODE=offline.
"""

import json
import os
import time
from pathlib import Path

import litellm
import yaml
from dotenv import load_dotenv

from common.contracts import ModelCall

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
CONFIG = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))
PROFILES: dict[str, dict] = CONFIG["models"]
LEVEL = {"easy": 1, "medium": 2, "hard": 3}
litellm.suppress_debug_info = True


def llm_mode() -> str:
    forced = os.getenv("LLM_MODE", "").lower()
    if forced in ("live", "offline"):
        return forced
    return "live" if os.getenv("OPENROUTER_API_KEY") else "offline"


def _simulated_answer(alias: str, difficulty: str, expected: dict) -> str:
    """Offline only: a model weaker than the task drops a required field."""
    if LEVEL[PROFILES[alias]["offline_skill"]] >= LEVEL[difficulty] or not expected:
        return json.dumps(expected)
    damaged = dict(expected)
    damaged.pop(sorted(damaged)[-1])
    return json.dumps(damaged)


def call_model(alias: str, prompt: str, *, step_id: str, difficulty: str = "easy",
               system: str = "You are a precise business assistant. Answer with JSON only.",
               offline_answer: dict | None = None) -> tuple[str, ModelCall]:
    """Call one configured model. Returns (text, usage record)."""
    profile = PROFILES[alias]
    kwargs = {"model": profile["model"], "num_retries": 2, "timeout": 60,
              "messages": [{"role": "system", "content": system},
                           {"role": "user", "content": prompt}]}
    if llm_mode() == "offline":
        kwargs["mock_response"] = _simulated_answer(alias, difficulty, offline_answer or {})

    start = time.perf_counter()
    try:
        response = litellm.completion(**kwargs)  # LiteLLM retries transient errors itself
    except Exception as exc:  # noqa: BLE001 - provider down, no key, rate limit...
        return "", ModelCall(step_id=step_id, model_alias=alias, model_id=profile["model"],
                             latency_ms=round((time.perf_counter() - start) * 1000, 1),
                             problem=f"provider error: {type(exc).__name__}: {str(exc)[:200]}")
    latency_ms = (time.perf_counter() - start) * 1000

    usage = getattr(response, "usage", None)
    tokens_in = getattr(usage, "prompt_tokens", 0) or 0
    tokens_out = getattr(usage, "completion_tokens", 0) or 0
    cost = (getattr(response, "_hidden_params", {}) or {}).get("response_cost")
    if cost is None:  # provider gave no cost: use our price table
        cost = (tokens_in * profile["price_in"] + tokens_out * profile["price_out"]) / 1e6
    text = response.choices[0].message.content or ""
    return text, ModelCall(step_id=step_id, model_alias=alias, model_id=profile["model"],
                           input_tokens=tokens_in, output_tokens=tokens_out,
                           latency_ms=round(latency_ms, 1), cost_usd=float(cost))


def parse_json(text: str) -> dict | None:
    """Parse a JSON object from model text (tolerates ```json fences). None if invalid."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
