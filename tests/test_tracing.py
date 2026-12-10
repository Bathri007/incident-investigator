"""Tracing records the investigation, LLM calls and tool calls, and never breaks a run."""

from agent.llm import LLMResult, Usage
from agent.state import Event
from agent.tracing import LangfuseTracer, TracedLLM, Tracer, get_tracer
from agent.types import Alert


class FakeObs:
    def __init__(self, log, **kw) -> None:
        self.log, self.kw = log, kw
        log.append(kw)

    def start_observation(self, **kw):
        return FakeObs(self.log, **kw)

    def update(self, **kw) -> None:
        self.log.append({"update": kw})

    def end(self) -> None: ...


class FakeClient:
    def __init__(self) -> None:
        self.log: list[dict] = []

    def start_observation(self, **kw):
        return FakeObs(self.log, **kw)

    def flush(self) -> None:
        self.log.append({"flushed": True})


class EchoLLM:
    provider, model = "fake", "fake"

    def ask_json(self, system, user, schema):
        return LLMResult(
            answer=Alert(alertname="x", service="y"),
            usage=Usage(
                provider="fake", model="fake", input_tokens=5, output_tokens=2, cost_usd=0.01
            ),
        )


def test_no_keys_means_no_op(monkeypatch) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    assert type(get_tracer()) is Tracer


def test_langfuse_observations() -> None:
    tracer = LangfuseTracer.__new__(LangfuseTracer)
    tracer.client, tracer.root = FakeClient(), None
    tracer.start("inv1", {"alertname": "HighCPU"})
    TracedLLM(EchoLLM(), tracer).ask_json("sys", "user", Alert)
    tracer.event(
        Event(node="investigate", kind="tool_call", message="m", data={"tool": "query_metrics"})
    )
    tracer.event(Event(node="investigate", kind="injection", message="m"))
    tracer.event(Event(node="triage", kind="node_start", message="m"))
    tracer.end("reported", {"service": "y"})
    kinds = [e.get("as_type") for e in tracer.client.log if "as_type" in e]
    assert kinds == ["agent", "generation", "tool", "guardrail"]
    gen = tracer.client.log[1]
    assert (
        gen["usage_details"] == {"input": 5, "output": 2} and gen["cost_details"]["total"] == 0.01
    )
    assert {"flushed": True} in tracer.client.log


def test_tracing_errors_are_swallowed() -> None:
    class Broken:
        def start_observation(self, **kw):
            raise ConnectionError("langfuse down")

        def flush(self):
            raise ConnectionError("langfuse down")

    tracer = LangfuseTracer.__new__(LangfuseTracer)
    tracer.client, tracer.root = Broken(), None
    tracer.start("inv1", {})
    TracedLLM(EchoLLM(), tracer).ask_json("sys", "user", Alert)
    tracer.end("reported", None)
