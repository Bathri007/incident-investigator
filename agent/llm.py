"""One small interface over the LLM providers we support.

- anthropic: Claude through the official Anthropic SDK.
- gemini:    Gemini through Google's official Gen AI SDK (google-genai).
- ollama:    a local model through Ollama's HTTP API (no cost, no key).

Callers ask for a JSON answer that matches a Pydantic model and get back the
parsed answer plus token usage and an estimated cost in US dollars.
Settings come from the environment (see .env.example): LLM_PROVIDER, LLM_MODEL,
LLM_API_KEY, LLM_EFFORT, OLLAMA_BASE_URL, OLLAMA_MODEL.
"""

from __future__ import annotations

import re
import time
from abc import ABC, abstractmethod
from typing import TypeVar

import httpx
from pydantic import BaseModel, Field

from scripts.common import setting

T = TypeVar("T", bound=BaseModel)

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
# Hydrogen is on the Gemini free tier; Carbon and Neon need billing turned on.
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
# Per-minute rate limits: wait and retry when Gemini asks for at most this long.
MAX_RATE_LIMIT_WAIT_S = 90
MAX_RATE_LIMIT_RETRIES = 6
# Server overload (500/503/504): wait 10, 20, 40, 60, 60 s, then give up (about 3 min).
OVERLOAD_WAITS_S = (10, 20, 40, 60, 60)
DEFAULT_EFFORT = "high"
MAX_TOKENS = 16000

# US dollars per million tokens: (input, output, cache read).
# Source: Anthropic pricing as of 2026-11. Cache writes cost 1.25x input.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    # Gemini API, paid tier, standard (Google pricing page, 2026-12). Output includes
    # thinking tokens. Gemini caching is implicit: no write cost.
    "gemini-4-carbon": (4.00, 20.00, 0.20),
    "gemini-4-neon": (3.00, 15.00, 0.15),
    "gemini-4-hydrogen": (1.50, 7.50, 0.075),
    "gemini-3.8-flash": (0.75, 3.75, 0.075),  # rises to 1.50 / 7.50 on 2027-01-01
    "gemini-3.5-flash-lite": (0.30, 2.50, 0.03),
}

# Models that accept the server-side refusal fallback in its "default" form.
FALLBACK_MODELS = {
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model gave no usable answer (refusal, cut off, or bad JSON)."""


class Usage(BaseModel):
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    calls: int = 1

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            provider=self.provider,
            model=self.model,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cost_usd=round(self.cost_usd + other.cost_usd, 6),
            seconds=round(self.seconds + other.seconds, 3),
            calls=self.calls + other.calls,
        )


class LLMResult[T](BaseModel):
    answer: T
    usage: Usage
    notes: list[str] = Field(default_factory=list)


def estimate_cost(
    model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0
) -> float:
    """Cost in US dollars. Unknown models cost 0 and are flagged by the caller."""
    price = PRICES.get(model)
    if price is None:
        return 0.0
    p_in, p_out, p_cache = price
    total = inp * p_in + out * p_out + cache_read * p_cache + cache_write * p_in * 1.25
    return round(total / 1_000_000, 6)


class LLM(ABC):
    provider: str
    model: str

    @abstractmethod
    def ask_json(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        """Ask once and return an answer that validates against `schema`."""


class AnthropicLLM(LLM):
    provider = "anthropic"

    def __init__(self, model: str = "", api_key: str = "", effort: str = "") -> None:
        import anthropic

        self.model = model or DEFAULT_CLAUDE_MODEL
        self.effort = effort or DEFAULT_EFFORT
        # With no key the SDK looks for ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = anthropic.Anthropic(api_key=api_key or None)

    def ask_json(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        extra: dict = {}
        notes: list[str] = []
        if self.model in FALLBACK_MODELS:
            # If a safety classifier declines, the API retries on a fallback model.
            extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        start = time.monotonic()
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort},
                output_format=schema,
                **extra,
            )
        except TypeError as err:
            if "authentication" in str(err):
                raise LLMError(
                    "No Claude credentials. Set LLM_API_KEY in .env "
                    "(or run `ant auth login` when running on your own machine)."
                ) from err
            raise
        seconds = time.monotonic() - start
        if response.stop_reason == "refusal":
            raise LLMError(f"model refused: {response.stop_details}")
        if response.stop_reason == "max_tokens":
            raise LLMError("answer was cut off at max_tokens")
        if response.model != self.model:
            notes.append(f"answered by fallback model {response.model}")
        if response.model not in PRICES:
            notes.append(f"no price known for {response.model}; cost shown as 0")
        u = response.usage
        cache_read = u.cache_read_input_tokens or 0
        cache_write = u.cache_creation_input_tokens or 0
        usage = Usage(
            provider=self.provider,
            model=response.model,
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            cost_usd=estimate_cost(
                response.model, u.input_tokens, u.output_tokens, cache_read, cache_write
            ),
            seconds=round(seconds, 3),
        )
        answer = response.parsed_output
        if answer is None:
            raise LLMError("no parsed answer in the response")
        return LLMResult(answer=answer, usage=usage, notes=notes)


class OllamaLLM(LLM):
    provider = "ollama"

    def __init__(self, model: str, base_url: str = "http://localhost:11434") -> None:
        if not model:
            raise ValueError("Set OLLAMA_MODEL (for example qwen2.5:14b) to use Ollama.")
        self.model = model
        self.base_url = base_url.rstrip("/")

    def ask_json(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        body = {
            "model": self.model,
            "stream": False,
            "format": schema.model_json_schema(),
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        start = time.monotonic()
        resp = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=600)
        resp.raise_for_status()
        data = resp.json()
        try:
            answer = schema.model_validate_json(data["message"]["content"])
        except Exception as exc:  # noqa: BLE001 - any parse failure means no usable answer
            raise LLMError(f"Ollama answer did not match the schema: {exc}") from exc
        usage = Usage(
            provider=self.provider,
            model=self.model,
            input_tokens=data.get("prompt_eval_count", 0),
            output_tokens=data.get("eval_count", 0),
            seconds=round(time.monotonic() - start, 3),
        )
        return LLMResult(answer=answer, usage=usage)


# Gemini thinking levels. "xhigh" exists only on some models; others get "high".
_GEMINI_XHIGH_MODELS = {"gemini-4-neon", "gemini-4-hydrogen"}


def _inline_refs(schema: dict) -> dict:
    """Replace $ref/$defs with the definitions themselves, for the widest schema support."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class LLMQuotaError(RuntimeError):
    """The provider refused for quota or billing reasons, or stayed overloaded after
    several retries. Retrying straight away will not help.

    Not an LLMError on purpose: the agent turns LLMErrors into escalations, but a
    used-up quota should stop an eval run with one clear message instead.
    """


def _retry_delay(message: str) -> float | None:
    """Seconds from Gemini's 'Please retry in 1h2m3.4s' hint, or None."""
    match = re.search(r"retry in ((?:\d+h)?(?:\d+m)?(?:[\d.]+s)?)", message)
    if not match or not match.group(1):
        return None
    parts = re.findall(r"([\d.]+)([hms])", match.group(1))
    return sum(float(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in parts)


def _quota_details(message: str) -> str:
    """Google's own list of the limits that were hit, e.g. 'requests per day: 20'."""
    hits = re.findall(
        r"limit: (\d+), model: [\w.-]+, description: Generate content ([\w ]+?) limit", message
    )
    seen = dict.fromkeys(f"{what}: {limit}" for limit, what in hits)
    return f" Limits hit: {'; '.join(seen)}." if seen else ""


class GeminiLLM(LLM):
    provider = "gemini"

    def __init__(self, model: str = "", api_key: str = "", effort: str = "") -> None:
        from google import genai

        self.model = model or DEFAULT_GEMINI_MODEL
        self.effort = effort or DEFAULT_EFFORT
        # With no key the SDK reads GEMINI_API_KEY or GOOGLE_API_KEY from the environment.
        try:
            self.client = genai.Client(api_key=api_key or None)
        except ValueError as err:
            raise LLMError(
                "No Gemini credentials. Set LLM_API_KEY in .env to your Gemini API key."
            ) from err

    def _thinking_level(self):
        from google.genai import types

        level = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}.get(self.effort.lower())
        if level is None:  # xhigh or max
            level = "XHIGH" if self.model in _GEMINI_XHIGH_MODELS else "HIGH"
        return types.ThinkingLevel[level]

    def ask_json(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=_inline_refs(schema.model_json_schema()),
            thinking_config=types.ThinkingConfig(thinking_level=self._thinking_level()),
            max_output_tokens=MAX_TOKENS,
        )
        start = time.monotonic()
        usage = Usage(provider=self.provider, model=self.model, calls=0)
        prompt, last_error = user, ""
        for _attempt in range(2):  # one retry if the answer does not fit the schema
            response = self._generate(prompt, config)
            usage = usage + self._usage(response)
            candidate = (response.candidates or [None])[0]
            reason = getattr(candidate, "finish_reason", None)
            reason = getattr(reason, "name", str(reason or ""))
            if reason == "MAX_TOKENS":
                raise LLMError("answer was cut off at max_output_tokens")
            if reason and reason not in {"STOP", "FINISH_REASON_UNSPECIFIED"}:
                raise LLMError(f"Gemini stopped without an answer ({reason})")
            try:
                answer = schema.model_validate_json(response.text or "")
            except Exception as exc:  # noqa: BLE001 - retry once with the error shown
                last_error = str(exc)[:1500]
                prompt = (
                    f"{user}\n\nYour previous answer did not match the required JSON "
                    f"schema:\n{last_error}\nAnswer again with valid JSON only."
                )
                continue
            usage = usage.model_copy(update={"seconds": round(time.monotonic() - start, 3)})
            return LLMResult(answer=answer, usage=usage)
        raise LLMError(f"Gemini answer did not match the schema: {last_error}")

    def _generate(self, prompt: str, config):
        from google.genai import errors

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            try:
                return self._generate_with_overload_retry(prompt, config)
            except errors.ClientError as err:
                if err.code != 429:
                    raise
                text = str(err)
                delay = _retry_delay(text)
                if "limit: 0" in text:
                    raise LLMQuotaError(
                        f"{self.model} is not included in your Gemini plan (quota limit 0). "
                        "On the free tier use LLM_MODEL=gemini-4-hydrogen or gemini-3.8-flash, "
                        "or turn on billing in Google AI Studio."
                    ) from err
                if delay is None or delay > MAX_RATE_LIMIT_WAIT_S:
                    raise LLMQuotaError(
                        f"Gemini quota used up for {self.model}"
                        + (f"; it resets in about {delay / 3600:.1f} h" if delay else "")
                        + ". Wait, pick another LLM_MODEL, or turn on billing in Google AI Studio."
                        + _quota_details(text)
                    ) from err
                if attempt == MAX_RATE_LIMIT_RETRIES:
                    raise LLMQuotaError(
                        f"Gemini kept rate-limiting {self.model} after {attempt} retries."
                    ) from err
                time.sleep(delay + 1)
        raise AssertionError("unreachable")

    def _generate_with_overload_retry(self, prompt: str, config):
        from google.genai import errors

        for wait in (*OVERLOAD_WAITS_S, None):
            try:
                return self.client.models.generate_content(
                    model=self.model, contents=prompt, config=config
                )
            except errors.ServerError as err:
                if wait is None:
                    raise LLMQuotaError(
                        f"Gemini kept answering {err.code} (model overloaded) for {self.model} "
                        f"for about {sum(OVERLOAD_WAITS_S) // 60} minutes. Try again later, "
                        "or set another LLM_MODEL such as gemini-3.8-flash."
                    ) from err
                time.sleep(wait)
        raise AssertionError("unreachable")

    def _usage(self, response) -> Usage:
        meta = response.usage_metadata
        prompt = (meta.prompt_token_count or 0) if meta else 0
        cached = (meta.cached_content_token_count or 0) if meta else 0
        out = ((meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)) if meta else 0
        inp = max(prompt - cached, 0)  # the prompt count includes cached tokens
        return Usage(
            provider=self.provider,
            model=self.model,
            input_tokens=inp,
            output_tokens=out,
            cache_read_tokens=cached,
            cost_usd=estimate_cost(self.model, inp, out, cache_read=cached),
        )


def get_llm() -> LLM:
    """Build the LLM named by LLM_PROVIDER."""
    provider = setting("LLM_PROVIDER", "anthropic").lower()
    if provider == "anthropic":
        return AnthropicLLM(
            model=setting("LLM_MODEL", ""),
            api_key=setting("LLM_API_KEY", ""),
            effort=setting("LLM_EFFORT", ""),
        )
    if provider == "gemini":
        return GeminiLLM(
            model=setting("LLM_MODEL", ""),
            api_key=setting("LLM_API_KEY", ""),
            effort=setting("LLM_EFFORT", ""),
        )
    if provider == "ollama":
        return OllamaLLM(
            model=setting("OLLAMA_MODEL", ""),
            base_url=setting("OLLAMA_BASE_URL", "http://localhost:11434"),
        )
    raise ValueError(f"Unknown LLM_PROVIDER {provider!r}; use 'anthropic', 'gemini' or 'ollama'.")
