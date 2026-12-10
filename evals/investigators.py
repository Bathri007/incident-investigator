"""Named investigators the harness can run. Each takes (alert, backend) -> Diagnosis.

Add "@<model>" to an LLM investigator to compare models on the same fixtures:
  --investigators agent@gemini-4-hydrogen,agent@gemini-3.8-flash,agent@gemini-3.5-flash-lite
  --investigators agent@claude-opus-5-5,agent@claude-sonnet-5-5
Model ids starting with "gemini" use Gemini, the rest use Claude. Each provider
reads its key from LLM_API_KEY, so compare models of one provider per run.
"""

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


def _llm_for(model: str):
    from agent.llm import AnthropicLLM, GeminiLLM, get_llm
    from scripts.common import setting

    if not model:
        return get_llm()
    if model.startswith("gemini"):
        return GeminiLLM(
            model=model, api_key=setting("LLM_API_KEY", ""), effort=setting("LLM_EFFORT", "")
        )
    return AnthropicLLM(
        model=model, api_key=setting("LLM_API_KEY", ""), effort=setting("LLM_EFFORT", "")
    )


def build_investigator(name: str) -> Investigator:
    base, _, model = name.partition("@")
    if base not in INVESTIGATORS:
        raise ValueError(f"unknown investigator {name}")
    if model and base in {"baseline-deploy", "agent-ollama"}:
        raise ValueError(f"{base} does not take a model; drop the @{model}")
    if base == "baseline-deploy":
        from agent.baselines import latest_deploy_rule

        return latest_deploy_rule
    if base == "baseline-llm":
        from agent.baselines import single_llm_call

        llm = _llm_for(model)
        return lambda alert, backend: single_llm_call(alert, backend, llm)
    from agent.runner import eval_investigator

    if base == "agent-ollama":
        return eval_investigator(name)
    return eval_investigator(name, _llm_for(model))
