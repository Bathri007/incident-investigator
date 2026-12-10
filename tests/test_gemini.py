"""Gemini provider, tested with a fake client (no network, no key)."""

from types import SimpleNamespace

import pytest
from google.genai import types

from agent.llm import GeminiLLM, LLMError, estimate_cost, get_llm
from agent.types import Alert


def reply(text: str, reason: str = "STOP") -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=types.FinishReason[reason])],
        usage_metadata=SimpleNamespace(
            prompt_token_count=1000,
            cached_content_token_count=200,
            candidates_token_count=100,
            thoughts_token_count=50,
        ),
    )


class FakeModels:
    def __init__(self, replies) -> None:
        self.replies, self.calls = list(replies), []

    def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self.replies.pop(0)


def llm(replies, **kw) -> GeminiLLM:
    g = GeminiLLM(api_key="test-key", **kw)
    g.client = SimpleNamespace(models=FakeModels(replies))
    return g


GOOD = '{"alertname": "HighCPU", "service": "ad", "severity": "warning", "summary": ""}'


def test_structured_answer_usage_and_cost() -> None:
    g = llm([reply(GOOD)])
    result = g.ask_json("system text", "user text", Alert)
    assert result.answer.service == "ad"
    u = result.usage
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens, u.calls) == (800, 200, 150, 1)
    assert u.cost_usd == estimate_cost("gemini-4-hydrogen", 800, 150, cache_read=200) > 0
    cfg = g.client.models.calls[0]["config"]
    assert cfg.response_mime_type == "application/json"
    assert cfg.system_instruction == "system text"
    assert "$ref" not in str(cfg.response_json_schema)
    assert cfg.thinking_config.thinking_level == types.ThinkingLevel.HIGH


def test_retries_once_on_invalid_json() -> None:
    g = llm([reply("not json"), reply(GOOD)])
    result = g.ask_json("s", "u", Alert)
    assert result.answer.alertname == "HighCPU" and result.usage.calls == 2
    assert "did not match" in g.client.models.calls[1]["contents"]


def test_gives_up_after_two_bad_answers() -> None:
    with pytest.raises(LLMError, match="did not match"):
        llm([reply("{}"), reply("nope")]).ask_json("s", "u", Alert)


@pytest.mark.parametrize("reason", ["MAX_TOKENS", "SAFETY"])
def test_stopped_answers_raise(reason) -> None:
    with pytest.raises(LLMError):
        llm([reply(GOOD, reason)]).ask_json("s", "u", Alert)


def test_get_llm_picks_gemini(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "gemini-4-hydrogen")
    g = get_llm()
    assert isinstance(g, GeminiLLM) and g.model == "gemini-4-hydrogen"


def test_model_suffix_picks_provider(monkeypatch) -> None:
    from agent.llm import AnthropicLLM
    from evals.investigators import _llm_for

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    assert isinstance(_llm_for("gemini-3.8-flash"), GeminiLLM)
    assert isinstance(_llm_for("claude-sonnet-5-5"), AnthropicLLM)


def quota_error(msg: str):
    from google.genai import errors

    return errors.ClientError(
        429, {"error": {"code": 429, "message": msg, "status": "RESOURCE_EXHAUSTED"}}
    )


class RaisingModels(FakeModels):
    def generate_content(self, model, contents, config):
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def raising(replies) -> GeminiLLM:
    g = GeminiLLM(api_key="test-key")
    g.client = SimpleNamespace(models=RaisingModels(replies))
    return g


def test_retry_delay_parsing() -> None:
    from agent.llm import _retry_delay

    assert _retry_delay("Please retry in 13h42m0.47s.") == pytest.approx(49320.47)
    assert _retry_delay("Please retry in 7.5s.") == 7.5
    assert _retry_delay("no hint") is None


def test_model_not_in_plan_stops() -> None:
    from agent.llm import LLMQuotaError

    err = quota_error(
        "Quota exceeded for metric: x, limit: 0, model: gemini-4-carbon. Please retry in 13h42m0s."
    )
    with pytest.raises(LLMQuotaError, match="not included in your Gemini plan"):
        raising([err]).ask_json("s", "u", Alert)


def test_short_rate_limit_is_retried(monkeypatch) -> None:
    import agent.llm as llm_mod

    waits = []
    monkeypatch.setattr(llm_mod.time, "sleep", waits.append)
    g = raising([quota_error("per minute limit, limit: 10. Please retry in 4s."), reply(GOOD)])
    assert g.ask_json("s", "u", Alert).answer.service == "ad"
    assert waits == [5.0]


def test_daily_cap_stops() -> None:
    from agent.llm import LLMQuotaError

    with pytest.raises(LLMQuotaError, match="resets in about 5.0 h"):
        raising([quota_error("per day, limit: 50. Please retry in 5h0m0s.")]).ask_json(
            "s", "u", Alert
        )


def test_harness_stops_on_quota_error() -> None:
    from agent.llm import LLMQuotaError
    from evals.harness import evaluate_one

    def investigate(alert, backend):
        raise LLMQuotaError("used up")

    with pytest.raises(LLMQuotaError):
        evaluate_one("agent", investigate, None, None, None, {})


def server_error(code: int = 503):
    from google.genai import errors

    return errors.ServerError(
        code,
        {"error": {"code": code, "message": "This model is overloaded", "status": "UNAVAILABLE"}},
    )


def test_overload_is_retried(monkeypatch) -> None:
    import agent.llm as llm_mod

    waits = []
    monkeypatch.setattr(llm_mod.time, "sleep", waits.append)
    g = raising([server_error(), server_error(500), reply(GOOD)])
    assert g.ask_json("s", "u", Alert).answer.service == "ad"
    assert waits == [10, 20]


def test_lasting_overload_stops(monkeypatch) -> None:
    import agent.llm as llm_mod
    from agent.llm import LLMQuotaError

    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    with pytest.raises(LLMQuotaError, match="overloaded"):
        raising([server_error()] * 6).ask_json("s", "u", Alert)
