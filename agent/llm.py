"""One small interface over the LLM providers we support.

- anthropic: Claude through the official Anthropic SDK.
- ollama:    a local model through Ollama's HTTP API (no cost, no key).

Callers ask for a JSON answer that matches a Pydantic model and get back the
parsed answer plus token usage and an estimated cost in US dollars.
Settings come from the environment (see .env.example): LLM_PROVIDER, LLM_MODEL,
LLM_API_KEY, LLM_EFFORT, OLLAMA_BASE_URL, OLLAMA_MODEL.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import TypeVar

import httpx
from pydantic import BaseModel, Field

from scripts.common import setting

T = TypeVar("T", bound=BaseModel)

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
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


def get_llm() -> LLM:
    """Build the LLM named by LLM_PROVIDER."""
    provider = setting("LLM_PROVIDER", "anthropic").lower()
    if provider == "anthropic":
        return AnthropicLLM(
            model=setting("LLM_MODEL", ""),
            api_key=setting("LLM_API_KEY", ""),
            effort=setting("LLM_EFFORT", ""),
        )
    if provider == "ollama":
        return OllamaLLM(
            model=setting("OLLAMA_MODEL", ""),
            base_url=setting("OLLAMA_BASE_URL", "http://localhost:11434"),
        )
    raise ValueError(f"Unknown LLM_PROVIDER {provider!r}; use 'anthropic' or 'ollama'.")
