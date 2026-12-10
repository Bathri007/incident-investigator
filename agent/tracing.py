"""Optional Langfuse tracing. Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set.

One trace per investigation: an "agent" observation as the root, a "generation"
for every LLM call (with tokens and cost), and a "tool" observation for every
tool call. Tracing never breaks an investigation: errors are swallowed.
"""

from typing import Any

from agent.llm import LLM, LLMResult, T
from agent.state import Event
from scripts.common import setting


class Tracer:
    """No-op tracer, used when Langfuse is not configured."""

    def start(self, investigation_id: str, alert: dict[str, Any]) -> None: ...

    def llm_call(self, system: str, user: str, result: LLMResult | None, error: str = ""): ...

    def event(self, event: Event) -> None: ...

    def end(self, status: str, report: dict[str, Any] | None) -> None: ...


class LangfuseTracer(Tracer):
    def __init__(self) -> None:
        from langfuse import Langfuse

        self.client = Langfuse(
            public_key=setting("LANGFUSE_PUBLIC_KEY", ""),
            secret_key=setting("LANGFUSE_SECRET_KEY", ""),
            host=setting("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        )
        self.root: Any = None

    def _safe(self, fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001 - tracing must never break the agent
            return None

    def start(self, investigation_id: str, alert: dict[str, Any]) -> None:
        self.root = self._safe(
            self.client.start_observation,
            name="investigation",
            as_type="agent",
            input=alert,
            metadata={"investigation_id": investigation_id},
        )

    def llm_call(self, system: str, user: str, result: LLMResult | None, error: str = ""):
        if self.root is None:
            return
        kwargs: dict[str, Any] = {
            "name": "llm",
            "as_type": "generation",
            "input": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if result is not None:
            u = result.usage
            kwargs |= {
                "model": u.model,
                "output": result.answer.model_dump(mode="json"),
                "usage_details": {"input": u.input_tokens, "output": u.output_tokens},
                "cost_details": {"total": u.cost_usd},
            }
        else:
            kwargs |= {"level": "ERROR", "status_message": error[:500]}
        gen = self._safe(self.root.start_observation, **kwargs)
        if gen is not None:
            self._safe(gen.end)

    def event(self, event: Event) -> None:
        if self.root is None or event.kind not in {
            "tool_call",
            "verdict",
            "injection",
            "approval",
            "executed",
            "blocked",
        }:
            return
        as_type = (
            "tool"
            if event.kind == "tool_call"
            else ("guardrail" if event.kind in {"injection", "blocked"} else "span")
        )
        obs = self._safe(
            self.root.start_observation,
            name=event.data.get("tool", event.kind),
            as_type=as_type,
            input=event.data,
            output=event.message,
        )
        if obs is not None:
            self._safe(obs.end)

    def end(self, status: str, report: dict[str, Any] | None) -> None:
        if self.root is None:
            return
        self._safe(self.root.update, output={"status": status, "report": report})
        self._safe(self.root.end)
        self._safe(self.client.flush)


def get_tracer() -> Tracer:
    if setting("LANGFUSE_PUBLIC_KEY", "") and setting("LANGFUSE_SECRET_KEY", ""):
        try:
            return LangfuseTracer()
        except Exception:  # noqa: BLE001
            return Tracer()
    return Tracer()


class TracedLLM(LLM):
    """Wraps an LLM so every call is sent to the tracer."""

    def __init__(self, inner: LLM, tracer: Tracer) -> None:
        self.inner, self.tracer = inner, tracer
        self.provider, self.model = inner.provider, inner.model

    def ask_json(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        try:
            result = self.inner.ask_json(system, user, schema)
        except Exception as err:
            self.tracer.llm_call(system, user, None, error=str(err))
            raise
        self.tracer.llm_call(system, user, result)
        return result
