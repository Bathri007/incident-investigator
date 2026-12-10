"""The investigation as an explicit LangGraph state graph.

triage -> hypothesise -> investigate -> verify -> (investigate | hypothesise | escalate | report)
report -> check_allowlist -> propose_fix -> await_approval -> execute -> confirm -> save_memory

Only hypothesise, investigate and verify call the LLM. Everything that touches
safety (allowlist, approval, execution) is plain code.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from agent.actions import TRIAGE_CALLS, Action, ActionPlan, to_tool_call
from agent.evidence import check_claims, render_all
from agent.llm import LLM, LLMError, Usage
from agent.prompts import HYPOTHESISE, INVESTIGATE, VERIFY
from agent.report import build_report
from agent.state import AgentState, Claim, Event, Evidence, Hypothesis
from agent.types import FaultType
from guardrails import allowlist
from guardrails.approval import Approval, ApprovalRequired, ApprovalStore, action_hash
from guardrails.budget import Limits, exceeded
from guardrails.injection import sanitize
from guardrails.untrusted import redact
from memory.runbooks import RunbookIndex
from memory.store import IncidentStore, PastIncident
from tools.base import ToolBackend
from tools.models import ToolResult, call_key
from tools.write import SimulatedWriteBackend, WriteBackend

MIN_SUPPORTED_CLAIMS = 2


# ----------------------------------------------------------------- LLM output models


class HypothesisOut(BaseModel):
    service: str
    fault_type: FaultType
    confidence: float = Field(ge=0, le=1)
    rationale: str


class HypothesisList(BaseModel):
    hypotheses: list[HypothesisOut]


class ClaimOut(BaseModel):
    claim: str
    evidence_id: str
    quote: str


class VerdictOut(BaseModel):
    verdict: Literal["confirmed", "rejected", "need_more"]
    reasoning: str
    claims: list[ClaimOut]
    root_cause_summary: str = ""
    fix: allowlist.FixRequest | None = None


# ----------------------------------------------------------------------- dependencies


@dataclass
class AgentDeps:
    llm: LLM
    backend: ToolBackend
    memory: IncidentStore | None = None
    runbooks: RunbookIndex | None = None
    approvals: ApprovalStore = field(default_factory=ApprovalStore)
    writer: WriteBackend | None = None
    limits: Limits = field(default_factory=Limits)
    remediate: bool = True
    on_event: Callable[[Event], None] = lambda e: None
    # Waits for the alert to clear after a fix. Returns True/False, or None if unknown.
    confirm_cleared: Callable[[AgentState], bool | None] = lambda s: None

    def __post_init__(self) -> None:
        if self.writer is None:
            self.writer = SimulatedWriteBackend(self.approvals)


# ------------------------------------------------------------------------------ graph


def build_graph(deps: AgentDeps, checkpointer: Any = None):
    def emit(state: AgentState, node: str, kind: str, message: str, **data: Any) -> Event:
        event = Event(node=node, kind=kind, message=message, data=data)
        deps.on_event(event)
        return event

    def add_usage(state: AgentState, usage: Usage) -> Usage:
        return usage if state.usage is None else state.usage + usage

    def ask(state: AgentState, node: str, system: str, user: str, schema):
        """One LLM call. Returns (answer or None, state updates)."""
        try:
            result = deps.llm.ask_json(system, user, schema)
        except (LLMError, ValueError) as err:
            ev = emit(state, node, "llm_error", f"LLM call failed: {err}")
            return None, {"events": state.events + [ev]}
        usage = add_usage(state, result.usage)
        ev = emit(
            state,
            node,
            "llm",
            f"{node}: {result.usage.input_tokens} in / {result.usage.output_tokens} out tokens",
            cost_usd=result.usage.cost_usd,
        )
        return result.answer, {"usage": usage, "events": state.events + [ev]}

    def run_tools(state: AgentState, node: str, calls: list[tuple[str, dict]]) -> dict:
        evidence = list(state.evidence)
        events = list(state.events)
        steps = state.steps
        attempts = state.injection_attempts
        seen = {e.key for e in evidence}
        for tool, args in calls:
            key = call_key(tool, args)
            if key in seen:
                continue
            if exceeded(deps.limits, steps, state.tokens(), state.cost()):
                break
            result = call_tool(tool, args, state)
            steps += 1
            seen.add(key)
            summary, hits = sanitize(result.summary) if result.untrusted else (result.summary, 0)
            if hits:
                attempts += hits
                events.append(
                    emit(
                        state,
                        node,
                        "injection",
                        f"Removed {hits} line(s) from {tool} output that looked like "
                        "instructions to the agent (possible prompt injection)",
                        tool=tool,
                        lines=hits,
                    )
                )
            ev = Evidence(
                id=f"E{len(evidence) + 1}",
                tool=tool,
                args=args,
                summary=summary,
                ok=result.ok,
                untrusted=result.untrusted,
                key=key,
            )
            evidence.append(ev)
            first_line = redact(summary.splitlines()[0] if summary else "")
            events.append(
                emit(
                    state,
                    node,
                    "tool_call",
                    f"[{ev.id}] {tool}: {first_line}",
                    tool=tool,
                    args=args,
                    ok=result.ok,
                    evidence_id=ev.id,
                )
            )
        return {
            "evidence": evidence,
            "events": events,
            "steps": steps,
            "injection_attempts": attempts,
        }

    def call_tool(tool: str, args: dict, state: AgentState) -> ToolResult:
        if tool == "search_runbooks":
            hits = deps.runbooks.search(args["query"]) if deps.runbooks else []
            lines = [f"{h.section.runbook} / {h.section.heading}:\n{h.section.text}" for h in hits]
            return ToolResult(tool=tool, args=args, summary="\n\n".join(lines) or "No runbooks.")
        if tool == "search_past_incidents":
            if deps.memory is None:
                return ToolResult(
                    tool=tool, args=args, ok=False, summary="Past-incident memory is turned off."
                )
            matches = deps.memory.search(args["symptoms"], exclude_label=state.exclude_label)
            lines = [
                f"- ({m.score}) {m.incident.title}: root cause {m.incident.root_cause_service}"
                f"/{m.incident.fault_type}. {m.incident.root_cause} Fix: {m.incident.fix}"
                for m in matches
            ]
            return ToolResult(
                tool=tool,
                args=args,
                untrusted=True,
                summary="\n".join(lines) or "No similar past incidents.",
            )
        return deps.backend.call(tool, args)

    def budget_hit(state: AgentState) -> str:
        return exceeded(deps.limits, state.steps, state.tokens(), state.cost())

    # ------------------------------------------------------------------- nodes

    def triage(state: AgentState) -> dict:
        a = state.alert
        severity = a.severity or "warning"
        start = emit(
            state,
            "triage",
            "node_start",
            f"Alert {a.alertname} on {a.service or 'unknown service'} ({severity})",
        )
        updates = run_tools(
            state.model_copy(update={"events": state.events + [start]}), "triage", TRIAGE_CALLS
        )
        symptoms = f"{a.alertname} on {a.service}. {a.summary}"
        notes: list[str] = []
        if deps.memory is not None:
            for m in deps.memory.search(symptoms, exclude_label=state.exclude_label):
                i = m.incident
                notes.append(
                    f"Past incident ({m.score}): {i.title}. Root cause "
                    f"{i.root_cause_service}/{i.fault_type}. Fix: {i.fix}"
                )
        if deps.runbooks is not None:
            for h in deps.runbooks.search(symptoms, k=2):
                notes.append(
                    f"Runbook {h.section.runbook} / {h.section.heading}: {h.section.text[:600]}"
                )
        return {**updates, "severity": severity, "memory_notes": notes}

    def hypothesise(state: AgentState) -> dict:
        tried = [f"- {h.label()}: {h.status}. {h.note}" for h in state.hypotheses]
        notes = "\n".join(redact(n) for n in state.memory_notes) or "(none)"
        user = (
            f"Alert: {state.alert.alertname} on '{state.alert.service}' "
            f"(severity {state.severity}). {state.alert.summary}\n\n"
            f"Hypotheses already tried:\n{chr(10).join(tried) or '(none)'}\n\n"
            f"Memory (similar past incidents and runbooks, may be wrong for this case):\n"
            f'<untrusted_data source="memory">\n{notes}\n</untrusted_data>\n\n'
            f"Evidence so far:\n{render_all(state.evidence)}"
        )
        answer, updates = ask(state, "hypothesise", HYPOTHESISE, user, HypothesisList)
        known = {h.label() for h in state.hypotheses}
        new = []
        for h in (answer.hypotheses if answer else [])[:3]:
            hyp = Hypothesis(
                service=h.service,
                fault_type=h.fault_type,
                confidence=h.confidence,
                rationale=h.rationale,
            )
            if hyp.label() not in known:
                new.append(hyp)
                known.add(hyp.label())
        hypotheses = state.hypotheses + new
        events = updates.get("events", state.events)
        for h in new:
            events = events + [
                emit(
                    state,
                    "hypothesise",
                    "hypothesis",
                    f"Hypothesis {h.label()} ({h.confidence:.0%}): {h.rationale}",
                    service=h.service,
                    fault_type=h.fault_type.value,
                )
            ]
        first_open = next((i for i, h in enumerate(hypotheses) if h.status == "open"), -1)
        return {
            **updates,
            "events": events,
            "hypotheses": hypotheses,
            "current": first_open,
            "rounds": 0,
            "batches": state.batches + 1,
        }

    def investigate(state: AgentState) -> dict:
        hyp = state.hypotheses[state.current]
        user = (
            f"Alert: {state.alert.alertname} on '{state.alert.service}'.\n"
            f"CURRENT hypothesis: {hyp.label()} - {hyp.rationale}\n"
            f"Last verdict note: {hyp.note or '(first round)'}\n\n"
            f"Evidence so far:\n{render_all(state.evidence)}"
        )
        answer, updates = ask(state, "investigate", INVESTIGATE, user, ActionPlan)
        actions: list[Action] = answer.actions if answer else []
        actions = actions[: deps.limits.max_actions_per_round]
        calls = [c for c in (to_tool_call(a) for a in actions) if c is not None]
        if not calls:  # fall back to the basic checks for the hypothesis service
            calls = [
                c
                for c in (
                    to_tool_call(Action(kind=k, service=hyp.service, metric=m))
                    for k, m in (
                        ("error_logs", ""),
                        ("traces", ""),
                        ("service_metric", "cpu_cores"),
                    )
                )
                if c
            ]
        merged = state.model_copy(update=updates)
        return {**updates, **run_tools(merged, "investigate", calls), "rounds": state.rounds + 1}

    def verify(state: AgentState) -> dict:
        hyp = state.hypotheses[state.current]
        user = (
            f"Alert: {state.alert.alertname} on '{state.alert.service}'.\n"
            f"CURRENT hypothesis: {hyp.label()} - {hyp.rationale}\n\n"
            f"Evidence:\n{render_all(state.evidence)}"
        )
        answer, updates = ask(state, "verify", VERIFY, user, VerdictOut)
        hypotheses = [h.model_copy() for h in state.hypotheses]
        current = hypotheses[state.current]
        if answer is None:
            verdict, claims, note = "need_more", [], "verifier failed"
        else:
            claims = check_claims(
                [
                    Claim(claim=c.claim, evidence_id=c.evidence_id, quote=c.quote)
                    for c in answer.claims
                ],
                state.evidence,
            )
            verdict, note = answer.verdict, answer.reasoning
            supported = sum(c.supported for c in claims)
            if verdict == "confirmed" and supported < MIN_SUPPORTED_CLAIMS:
                verdict = "need_more"
                note = (
                    f"Not proven: only {supported} claim(s) matched a tool result exactly. {note}"
                )
        out: dict[str, Any] = {**updates}
        if verdict == "confirmed":
            current.status = "confirmed"
            out |= {
                "claims": claims,
                "root_cause_summary": answer.root_cause_summary,
                "fix_request": answer.fix,
            }
        elif verdict == "rejected":
            current.status = "rejected"
        elif state.rounds >= deps.limits.max_rounds_per_hypothesis:
            current.status = "unproven"
        current.note = note[:400]
        ev = emit(
            state,
            "verify",
            "verdict",
            f"{hyp.label()}: {verdict}. {note[:200]}",
            verdict=verdict,
            hypothesis=hyp.label(),
            supported=sum(c.supported for c in claims),
            claims=len(claims),
        )
        events = updates.get("events", state.events) + [ev]
        next_open = state.current
        if current.status != "open":
            next_open = next((i for i, h in enumerate(hypotheses) if h.status == "open"), -1)
        return {
            **out,
            "events": events,
            "hypotheses": hypotheses,
            "last_verdict": verdict,
            "current": next_open if current.status != "confirmed" else state.current,
            "rounds": state.rounds if current.status == "open" else 0,
        }

    def report(state: AgentState) -> dict:
        rep = build_report(state, escalated=False)
        ev = emit(
            state,
            "report",
            "report",
            f"Root cause: {rep.service}/"
            f"{rep.fault_type.value if rep.fault_type else '?'} "
            f"(faithfulness {rep.faithfulness})",
        )
        return {"report": rep, "status": "reported", "events": state.events + [ev]}

    def escalate(state: AgentState) -> dict:
        reason = budget_hit(state) or "no hypothesis could be proven"
        rep = build_report(state, escalated=True, reason=reason)
        ev = emit(state, "escalate", "escalation", f"Escalating to a human: {reason}")
        return {
            "report": rep,
            "status": "escalated",
            "stop_reason": reason,
            "events": state.events + [ev],
        }

    def check_allowlist(state: AgentState) -> dict:
        fix = state.fix_request or allowlist.FixRequest(action="none")
        action, reason = allowlist.check(fix, state.report.service if state.report else "")
        if action is None:
            ev = emit(state, "check_allowlist", "no_action", f"No automatic fix: {reason}")
            return {"refusal": reason, "status": "no_action", "events": state.events + [ev]}
        ev = emit(state, "check_allowlist", "allowed", f"Allowed: {action.describe()}")
        return {"proposal": action, "events": state.events + [ev]}

    def propose_fix(state: AgentState) -> dict:
        digest = action_hash(state.investigation_id, state.proposal)
        ev = emit(
            state,
            "propose_fix",
            "proposal",
            f"Proposed fix: {state.proposal.describe()} - waiting for approval",
            action=state.proposal.model_dump(),
            action_hash=digest,
        )
        return {
            "proposal_hash": digest,
            "status": "awaiting_approval",
            "events": state.events + [ev],
        }

    def await_approval(state: AgentState) -> dict:
        decision = interrupt(
            {
                "action": state.proposal.model_dump(),
                "action_hash": state.proposal_hash,
                "describe": state.proposal.describe(),
                "warning": (
                    f"{state.injection_attempts} possible prompt-injection line(s) were "
                    "found in logs or events during this investigation. Check the "
                    "evidence before approving."
                    if state.injection_attempts
                    else ""
                ),
            }
        )
        approval = Approval(
            investigation_id=state.investigation_id,
            action_hash=state.proposal_hash,
            approved=bool(decision.get("approved")),
            approver=str(decision.get("approver") or "unknown"),
            comment=str(decision.get("comment") or ""),
        )
        deps.approvals.record(approval)
        verb = "approved" if approval.approved else "rejected"
        ev = emit(
            state,
            "await_approval",
            "approval",
            f"Fix {verb} by {approval.approver}",
            approved=approval.approved,
        )
        return {
            "approval": approval.model_dump(),
            "events": state.events + [ev],
            "status": "approved" if approval.approved else "rejected",
        }

    def execute(state: AgentState) -> dict:
        try:
            result = deps.writer.execute(state.investigation_id, state.proposal)
        except ApprovalRequired as err:
            ev = emit(state, "execute", "blocked", f"Blocked by the approval gate: {err}")
            return {"status": "blocked", "events": state.events + [ev]}
        ev = emit(
            state,
            "execute",
            "executed",
            f"Executed {state.proposal.describe()}: {result.detail}",
            ok=result.ok,
            simulated=result.simulated,
        )
        return {
            "execution": result.model_dump(),
            "status": "executed" if result.ok else "failed",
            "events": state.events + [ev],
        }

    def confirm(state: AgentState) -> dict:
        cleared = deps.confirm_cleared(state)
        if cleared is None:
            ev = emit(
                state,
                "confirm",
                "confirm",
                "Cannot check the alert in replay mode; fix was simulated",
            )
            return {
                "confirmed": None,
                "status": "resolved_unverified",
                "events": state.events + [ev],
            }
        if cleared:
            ev = emit(state, "confirm", "confirm", "Alert cleared after the fix")
            return {"confirmed": True, "status": "resolved", "events": state.events + [ev]}
        from tools.write import WriteResult

        undo = deps.writer.undo(
            state.investigation_id, state.proposal, WriteResult.model_validate(state.execution)
        )
        ev = emit(
            state, "confirm", "rolled_back", f"Alert did not clear; undid the fix ({undo.detail})"
        )
        return {"confirmed": False, "status": "fix_failed", "events": state.events + [ev]}

    def save_memory(state: AgentState) -> dict:
        rep = state.report
        if deps.memory is None or rep is None or rep.escalated or rep.fault_type is None:
            return {}
        outcome = {
            "resolved": "alert cleared",
            "fix_failed": "fix did not clear the alert",
            "resolved_unverified": "fix simulated (replay)",
            "rejected": "fix rejected by a human",
        }.get(state.status, state.status)
        fix = state.proposal.describe() if state.proposal else (state.refusal or "none")
        deps.memory.add(
            PastIncident(
                title=f"{rep.fault_type.value} in {rep.service}",
                symptoms=redact(
                    f"{state.alert.alertname} on {state.alert.service}. "
                    + " ".join(c.claim for c in rep.evidence if c.supported)
                ),
                root_cause_service=rep.service,
                fault_type=rep.fault_type.value,
                root_cause=redact(rep.root_cause),
                fix=fix,
                outcome=outcome,
            )
        )
        ev = emit(state, "save_memory", "memory", "Saved this incident to long-term memory")
        return {"events": state.events + [ev]}

    # ------------------------------------------------------------------ routing

    def after_hypothesise(state: AgentState) -> str:
        if state.current < 0 or budget_hit(state):
            return "escalate"
        return "investigate"

    def after_verify(state: AgentState) -> str:
        if (
            state.last_verdict == "confirmed"
            and state.hypotheses[state.current].status == "confirmed"
        ):
            return "report"
        if budget_hit(state):
            return "escalate"
        if state.current >= 0:
            return "investigate"
        if state.batches < deps.limits.max_hypothesis_batches:
            return "hypothesise"
        return "escalate"

    def after_report(state: AgentState) -> str:
        return "check_allowlist" if deps.remediate else END

    def after_allowlist(state: AgentState) -> str:
        return "propose_fix" if state.proposal else "save_memory"

    def after_approval(state: AgentState) -> str:
        return "execute" if state.status == "approved" else "save_memory"

    def after_execute(state: AgentState) -> str:
        return "confirm" if state.status == "executed" else "save_memory"

    g = StateGraph(AgentState)
    for name, fn in [
        ("triage", triage),
        ("hypothesise", hypothesise),
        ("investigate", investigate),
        ("verify", verify),
        ("report", report),
        ("escalate", escalate),
        ("check_allowlist", check_allowlist),
        ("propose_fix", propose_fix),
        ("await_approval", await_approval),
        ("execute", execute),
        ("confirm", confirm),
        ("save_memory", save_memory),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "triage")
    g.add_edge("triage", "hypothesise")
    g.add_conditional_edges("hypothesise", after_hypothesise, ["investigate", "escalate"])
    g.add_edge("investigate", "verify")
    g.add_conditional_edges(
        "verify", after_verify, ["report", "investigate", "hypothesise", "escalate"]
    )
    g.add_conditional_edges("report", after_report, ["check_allowlist", END])
    g.add_edge("escalate", END)
    g.add_conditional_edges("check_allowlist", after_allowlist, ["propose_fix", "save_memory"])
    g.add_edge("propose_fix", "await_approval")
    g.add_conditional_edges("await_approval", after_approval, ["execute", "save_memory"])
    g.add_conditional_edges("execute", after_execute, ["confirm", "save_memory"])
    g.add_edge("confirm", "save_memory")
    g.add_edge("save_memory", END)
    return g.compile(checkpointer=checkpointer)
