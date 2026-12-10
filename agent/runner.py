"""Run an investigation: build the dependencies, run the graph, collect the result."""

import time
import uuid
from collections.abc import Callable

from agent.graph import AgentDeps, build_graph
from agent.llm import LLM, OllamaLLM, get_llm
from agent.report import candidates
from agent.state import AgentState, Event
from agent.types import Alert, Diagnosis
from guardrails.budget import Limits
from memory.runbooks import RunbookIndex
from memory.store import IncidentStore, seeded_memory_store
from scripts.common import setting
from tools.base import ToolBackend


def investigate(
    alert: Alert,
    backend: ToolBackend,
    llm: LLM,
    memory: IncidentStore | None,
    runbooks: RunbookIndex | None,
    limits: Limits | None = None,
    exclude_label: str = "",
    on_event: Callable[[Event], None] = lambda e: None,
    name: str = "agent",
) -> tuple[Diagnosis, AgentState]:
    """Run the graph through the report (no remediation). Used by evals and the CLI."""
    started = time.monotonic()
    deps = AgentDeps(
        llm=llm,
        backend=backend,
        memory=memory,
        runbooks=runbooks,
        limits=limits or Limits.from_env(),
        remediate=False,
        on_event=on_event,
    )
    graph = build_graph(deps)
    state = AgentState(
        investigation_id=uuid.uuid4().hex[:12], alert=alert, exclude_label=exclude_label
    )
    final = AgentState.model_validate(graph.invoke(state, {"recursion_limit": 80}))
    report = final.report
    diagnosis = Diagnosis(
        investigator=name,
        candidates=candidates(final),
        steps=final.steps,
        seconds=round(time.monotonic() - started, 2),
        usage=final.usage,
        escalated=final.status == "escalated",
        error="" if report else "no report produced",
        report={
            "faithfulness": report.faithfulness if report else None,
            "unsafe_actions": deps.writer.executed_count(),
            "stop_reason": final.stop_reason,
        },
    )
    return diagnosis, final


def eval_investigator(name: str):
    """The harness calls this: (alert, backend) -> Diagnosis."""
    if name == "agent-ollama":
        llm: LLM = OllamaLLM(
            model=setting("OLLAMA_MODEL", ""),
            base_url=setting("OLLAMA_BASE_URL", "http://localhost:11434"),
        )
    else:
        llm = get_llm()
    runbooks = RunbookIndex.load()

    def run(alert: Alert, backend: ToolBackend) -> Diagnosis:
        # Fresh seeded memory per run, so runs do not learn from each other.
        memory = None if name == "agent-nomem" else seeded_memory_store()
        # Hide past incidents with the same answer as this test case.
        truth = getattr(backend, "fixture", {}).get("ground_truth") or {}
        label = (
            f"{truth['service']}/{truth['fault_type']}"
            if truth
            else getattr(backend, "eval_label", "")
        )
        diagnosis, _ = investigate(
            alert, backend, llm, memory, runbooks, exclude_label=label, name=name
        )
        return diagnosis

    return run
