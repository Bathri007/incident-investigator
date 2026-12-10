"""Turn the final state into a structured report (JSON) and markdown."""

from agent.evidence import faithfulness
from agent.state import AgentState, Hypothesis, Report
from agent.types import Candidate

_STATUS_ORDER = {"confirmed": 0, "open": 1, "unproven": 2, "rejected": 3}


def ranked_hypotheses(hypotheses: list[Hypothesis]) -> list[Hypothesis]:
    """Confirmed first, then open/unproven by confidence, rejected last."""
    return sorted(hypotheses, key=lambda h: (_STATUS_ORDER[h.status], -h.confidence))


def candidates(state: AgentState) -> list[Candidate]:
    out: list[Candidate] = []
    for h in ranked_hypotheses(state.hypotheses):
        if any(c.service == h.service and c.fault_type == h.fault_type for c in out):
            continue
        conf = h.confidence if h.status != "rejected" else min(h.confidence, 0.05)
        out.append(
            Candidate(
                service=h.service,
                fault_type=h.fault_type,
                confidence=conf,
                reason=f"{h.status}: {h.note[:200]}",
            )
        )
    return out[:3]


def build_report(state: AgentState, escalated: bool, reason: str = "") -> Report:
    ranked = ranked_hypotheses(state.hypotheses)
    best = ranked[0] if ranked else None
    claims = state.claims if not escalated else []
    fix = state.fix_request
    fix_text = "none"
    if fix and fix.action != "none":
        fix_text = f"{fix.action} {fix.deployment}" + (
            f" to {fix.replicas} replicas" if fix.action == "scale" else ""
        )
        if fix.why:
            fix_text += f" ({fix.why})"
    if escalated:
        root = f"Not proven ({reason}). Most likely: {best.label() if best else 'unknown'}."
    else:
        root = state.root_cause_summary or (best.rationale if best else "")
    timeline = [
        f"{e.at[11:19]} {e.node}: {e.message}"
        for e in state.events
        if e.kind not in {"llm", "node_start"}
    ]
    report = Report(
        root_cause=root,
        service=best.service if best else "",
        fault_type=best.fault_type if best else None,
        confidence=best.confidence if best else 0.0,
        escalated=escalated,
        evidence=claims,
        faithfulness=faithfulness(claims),
        proposed_fix=fix_text if not escalated else "none (escalated)",
        timeline=timeline,
        hypotheses=ranked,
    )
    report.markdown = to_markdown(report, state)
    return report


def to_markdown(r: Report, state: AgentState) -> str:
    by_id = {e.id: e for e in state.evidence}
    ft = r.fault_type.value if r.fault_type else "unknown"
    lines = [
        f"# Incident report: {state.alert.alertname} on {state.alert.service}",
        "",
        f"**Status:** {'ESCALATED - needs a human' if r.escalated else 'root cause found'}  ",
        f"**Root cause:** `{r.service}` - {ft} (confidence {r.confidence:.0%})  ",
        f"**Proposed fix:** {r.proposed_fix}",
        "",
        r.root_cause,
        "",
        "## Evidence",
    ]
    if not r.evidence:
        lines.append("_No proven claims._")
    for c in r.evidence:
        ev = by_id.get(c.evidence_id)
        mark = "verified" if c.supported else "NOT FOUND in tool output"
        call = f"{ev.tool} {ev.args}" if ev else "unknown call"
        lines.append(f'- {c.claim}  \n  [{c.evidence_id}] `{call}` - "{c.quote}" ({mark})')
    lines += ["", "## Hypotheses"]
    lines += [f"- {h.label()}: **{h.status}** - {h.note or h.rationale}" for h in r.hypotheses]
    lines += ["", "## Timeline"] + [f"- {t}" for t in r.timeline]
    if state.injection_attempts:
        lines += [
            "",
            f"**Warning:** {state.injection_attempts} line(s) that looked like "
            "instructions to the agent were removed from logs or events.",
        ]
    if r.faithfulness is not None:
        lines += [
            "",
            f"_Evidence faithfulness: {r.faithfulness:.0%} of claims matched a tool result._",
        ]
    return "\n".join(lines)
