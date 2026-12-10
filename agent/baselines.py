"""Two simple investigators the agent must beat.

1. single_llm_call: gather a fixed snapshot of telemetry, ask the LLM once.
2. latest_deploy_rule: "the most recent deploy is the cause", no LLM at all.
"""

import time

from pydantic import BaseModel, Field

from agent.llm import LLM, LLMError
from agent.types import FAULT_TYPE_HELP, Alert, Candidate, Diagnosis, FaultType
from guardrails.untrusted import UNTRUSTED_RULE, wrap_untrusted
from tools.base import ToolBackend
from tools.catalog import NAMESPACE, standard_calls
from tools.models import ToolResult


class RankedCauses(BaseModel):
    """The JSON the LLM must return."""

    candidates: list[Candidate] = Field(description="Up to 3 causes, most likely first.")


def fault_type_list() -> str:
    return "\n".join(f"- {ft.value}: {text}" for ft, text in FAULT_TYPE_HELP.items())


def render_result(result: ToolResult) -> str:
    head = f"### {result.tool} {result.args}"
    if not result.ok:
        return f"{head}\n(call failed: {result.summary})"
    body = wrap_untrusted(result.summary, result.tool) if result.untrusted else result.summary
    return f"{head}\n{body}"


def collect_snapshot(backend: ToolBackend) -> list[ToolResult]:
    return [backend.call(tool, args) for tool, args in standard_calls()]


SNAPSHOT_SYSTEM = f"""You are an experienced on-call site reliability engineer.
An alert fired in a microservice shop (the OpenTelemetry Demo on Kubernetes).
You get one snapshot of metrics, logs, traces, pod status, events and deploy history.
Find the root cause: the service where the fault started (not just where symptoms show)
and the type of fault. Return up to 3 ranked candidates.

Fault types:
{fault_type_list()}

{UNTRUSTED_RULE}"""


def single_llm_call(alert: Alert, backend: ToolBackend, llm: LLM) -> Diagnosis:
    started = time.monotonic()
    results = collect_snapshot(backend)
    snapshot = "\n\n".join(render_result(r) for r in results)
    user = (
        f"Alert: {alert.alertname} on service '{alert.service}' "
        f"(severity {alert.severity}). {alert.summary}\n\n"
        f"Telemetry snapshot (last 30 minutes):\n\n{snapshot}"
    )
    diagnosis = Diagnosis(investigator="baseline-llm", steps=len(results))
    try:
        result = llm.ask_json(SNAPSHOT_SYSTEM, user, RankedCauses)
        diagnosis.candidates = result.answer.candidates[:3]
        diagnosis.usage = result.usage
    except (LLMError, ValueError) as err:
        diagnosis.error = str(err)
    diagnosis.seconds = round(time.monotonic() - started, 2)
    return diagnosis


def guess_deploy_fault(changes: list[str]) -> FaultType:
    if any(".env." in c for c in changes):
        return FaultType.BAD_CONFIG
    return FaultType.BAD_DEPLOY


def latest_deploy_rule(alert: Alert, backend: ToolBackend) -> Diagnosis:
    """Blame the most recent rollouts, newest first."""
    started = time.monotonic()
    result = backend.call(
        "get_recent_deploys", {"service": "", "window": "2h", "namespace": NAMESPACE}
    )
    candidates: list[Candidate] = []
    for rollout in result.data.get("rollouts", []) if result.ok else []:
        if any(c.service == rollout["deployment"] for c in candidates):
            continue
        candidates.append(
            Candidate(
                service=rollout["deployment"],
                fault_type=guess_deploy_fault(rollout.get("changes", [])),
                confidence=0.5,
                reason=f"rolled out revision {rollout['revision']} at {rollout['created']}",
            )
        )
    if not candidates and alert.service:
        # No deploys in the window: the rule has nothing to go on, so blame the alert.
        candidates.append(
            Candidate(
                service=alert.service,
                fault_type=FaultType.BAD_DEPLOY,
                confidence=0.1,
                reason="no recent deploys; fell back to the alerting service",
            )
        )
    return Diagnosis(
        investigator="baseline-deploy",
        candidates=candidates[:3],
        steps=1,
        seconds=round(time.monotonic() - started, 3),
    )
