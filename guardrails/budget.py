"""Per-investigation budgets. When one runs out, the agent stops and escalates."""

from pydantic import BaseModel

from scripts.common import setting


class Limits(BaseModel):
    max_steps: int = 40  # tool calls
    max_tokens: int = 600_000  # input + output, all LLM calls
    max_cost_usd: float = 3.0
    max_rounds_per_hypothesis: int = 3
    max_hypothesis_batches: int = 2
    max_actions_per_round: int = 4

    @classmethod
    def from_env(cls) -> "Limits":
        return cls(
            max_steps=int(setting("BUDGET_MAX_STEPS", "40")),
            max_tokens=int(setting("BUDGET_MAX_TOKENS", "600000")),
            max_cost_usd=float(setting("BUDGET_MAX_COST_USD", "3.0")),
        )


def exceeded(limits: Limits, steps: int, tokens: int, cost_usd: float) -> str:
    """Return a reason string when any budget is used up, else ''."""
    if steps >= limits.max_steps:
        return f"step budget used up ({steps}/{limits.max_steps} tool calls)"
    if tokens >= limits.max_tokens:
        return f"token budget used up ({tokens}/{limits.max_tokens})"
    if cost_usd >= limits.max_cost_usd:
        return f"cost budget used up (${cost_usd:.2f}/${limits.max_cost_usd:.2f})"
    return ""
