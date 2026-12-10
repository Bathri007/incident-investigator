"""Named investigators the harness can run. Each takes (alert, backend) -> Diagnosis."""

from collections.abc import Callable

from agent.types import Alert, Diagnosis
from tools.base import ToolBackend

Investigator = Callable[[Alert, ToolBackend], Diagnosis]

INVESTIGATORS = {
    "baseline-deploy": "most recent deploy is the cause (no LLM)",
    "baseline-llm": "one LLM call over a fixed telemetry snapshot",
    "agent": "the LangGraph agent with memory",
    "agent-nomem": "the LangGraph agent without long-term memory",
    "agent-ollama": "the LangGraph agent on the local Ollama model",
}


def build_investigator(name: str) -> Investigator:
    if name == "baseline-deploy":
        from agent.baselines import latest_deploy_rule

        return latest_deploy_rule
    if name == "baseline-llm":
        from agent.baselines import single_llm_call
        from agent.llm import get_llm

        llm = get_llm()
        return lambda alert, backend: single_llm_call(alert, backend, llm)
    if name in {"agent", "agent-nomem", "agent-ollama"}:
        from agent.runner import eval_investigator

        return eval_investigator(name)
    raise ValueError(f"unknown investigator {name}")
