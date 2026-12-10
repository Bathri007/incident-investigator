"""The only cluster changes the agent may ever propose.

Three actions, one namespace, known deployments, small replica counts, and the
target must be the root-cause service the agent proved. Anything else is
refused before a human is even asked.
"""

from typing import Literal

from pydantic import BaseModel, Field

from tools.catalog import NAMESPACE, SERVICES

ALLOWED_ACTIONS = ("rollout_restart", "rollback_deploy", "scale")
ActionName = Literal["rollout_restart", "rollback_deploy", "scale"]
MIN_REPLICAS = 1
MAX_REPLICAS = 3
# Infrastructure the agent must never touch, even if it is in the namespace.
PROTECTED = {"flagd", "frontend-proxy"}


class FixRequest(BaseModel):
    """A fix as the LLM suggests it. 'none' means no allowlisted action helps."""

    action: Literal["rollout_restart", "rollback_deploy", "scale", "none"]
    deployment: str = ""
    replicas: int | None = None
    why: str = ""


class AllowedAction(BaseModel):
    action: ActionName
    deployment: str
    namespace: str = NAMESPACE
    replicas: int | None = Field(default=None, ge=MIN_REPLICAS, le=MAX_REPLICAS)
    why: str = ""

    def describe(self) -> str:
        extra = f" to {self.replicas} replicas" if self.action == "scale" else ""
        return f"{self.action} deployment/{self.deployment}{extra} in {self.namespace}"


def check(fix: FixRequest, root_cause_service: str) -> tuple[AllowedAction | None, str]:
    """Return (action, "") when allowed, or (None, reason) when refused."""
    if fix.action == "none":
        return None, "the agent found no allowlisted action that would help"
    if fix.action not in ALLOWED_ACTIONS:
        return None, f"action {fix.action!r} is not on the allowlist"
    if fix.deployment not in SERVICES:
        return None, f"deployment {fix.deployment!r} is not a known service"
    if fix.deployment in PROTECTED:
        return None, f"deployment {fix.deployment!r} is protected"
    if fix.deployment != root_cause_service:
        return None, (
            f"fix targets {fix.deployment!r} but the proven root cause is "
            f"{root_cause_service!r}; only the root-cause service may be changed"
        )
    if fix.action == "scale" and not (
        fix.replicas is not None and MIN_REPLICAS <= fix.replicas <= MAX_REPLICAS
    ):
        return None, f"scale needs replicas between {MIN_REPLICAS} and {MAX_REPLICAS}"
    replicas = fix.replicas if fix.action == "scale" else None
    return AllowedAction(
        action=fix.action, deployment=fix.deployment, replicas=replicas, why=fix.why
    ), ""
