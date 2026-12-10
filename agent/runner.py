"""Run an investigation: build the dependencies, run the graph, collect the result."""

import time
import uuid
from collections.abc import Callable

from agent.graph import AgentDeps, build_graph
from agent.llm import LLM, OllamaLLM, get_llm
from agent.report import candidates
from agent.state import AgentState, Event
from agent.types import Alert, Diagnosis
from guardrails.approval import ApprovalStore
from guardrails.budget import Limits
from memory.runbooks import RunbookIndex
from memory.store import IncidentStore, seeded_memory_store
from scripts.common import setting
from tools.base import ToolBackend
from tools.write import WriteBackend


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


def eval_investigator(name: str, llm: LLM | None = None):
    """The harness calls this: (alert, backend) -> Diagnosis.

    `name` may carry a model after "@" (agent@claude-sonnet-5-5); the caller then
    passes that model as `llm`.
    """
    base = name.split("@", 1)[0]
    if llm is None and base == "agent-ollama":
        llm = OllamaLLM(
            model=setting("OLLAMA_MODEL", ""),
            base_url=setting("OLLAMA_BASE_URL", "http://localhost:11434"),
        )
    elif llm is None:
        llm = get_llm()
    runbooks = RunbookIndex.load()

    def run(alert: Alert, backend: ToolBackend) -> Diagnosis:
        # Fresh seeded memory per run, so runs do not learn from each other.
        memory = None if base == "agent-nomem" else seeded_memory_store()
        # The harness sets eval_label ("service/fault_type") so memory can hide past
        # incidents with the same answer. The agent itself never sees the label.
        label = getattr(backend, "eval_label", "")
        diagnosis, _ = investigate(
            alert, backend, llm, memory, runbooks, exclude_label=label, name=name
        )
        return diagnosis

    return run


Approver = Callable[[dict], dict]


def investigate_and_remediate(
    alert: Alert,
    backend: ToolBackend,
    llm: LLM,
    memory: IncidentStore | None,
    runbooks: RunbookIndex | None,
    approve: Approver,
    exclude_label: str = "",
    limits: Limits | None = None,
    writer_factory: Callable[[ApprovalStore], WriteBackend] | None = None,
    confirm_cleared: Callable[[AgentState], bool | None] | None = None,
) -> tuple[AgentState, AgentDeps]:
    """Run the whole graph. `approve` plays the human at the approval step.

    By default fixes are simulated and the alert check is skipped (replay). The live
    recovery eval passes a kubectl writer and a real alert check.
    """
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    deps = AgentDeps(
        llm=llm,
        backend=backend,
        memory=memory,
        runbooks=runbooks,
        limits=limits or Limits.from_env(),
        remediate=True,
    )
    if writer_factory is not None:
        deps.writer = writer_factory(deps.approvals)
    if confirm_cleared is not None:
        deps.confirm_cleared = confirm_cleared
    graph = build_graph(deps, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": uuid.uuid4().hex}, "recursion_limit": 80}
    graph.invoke(
        AgentState(
            investigation_id=uuid.uuid4().hex[:12], alert=alert, exclude_label=exclude_label
        ),
        config,
    )
    snapshot = graph.get_state(config)
    while snapshot.next and snapshot.interrupts:
        graph.invoke(Command(resume=approve(snapshot.interrupts[0].value)), config)
        snapshot = graph.get_state(config)
    return AgentState.model_validate(snapshot.values), deps
