"""Check that report claims really come from tool results, and render evidence for prompts."""

import re

from agent.state import Claim, Evidence
from guardrails.untrusted import redact, wrap_untrusted

PROMPT_SUMMARY_CHARS = 1800
MIN_QUOTE_CHARS = 4


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def check_claims(claims: list[Claim], evidence: list[Evidence]) -> list[Claim]:
    """Mark each claim supported when its quote appears in the evidence it cites.

    The quote is compared with the redacted summary, because that is the text the
    model saw. A claim that cites a failed call or a missing id is unsupported.
    """
    by_id = {e.id: e for e in evidence}
    checked = []
    for claim in claims:
        ev = by_id.get(claim.evidence_id.strip())
        quote = _norm(claim.quote)
        supported = bool(
            ev and ev.ok and len(quote) >= MIN_QUOTE_CHARS and quote in _norm(redact(ev.summary))
        )
        checked.append(claim.model_copy(update={"supported": supported}))
    return checked


def faithfulness(claims: list[Claim]) -> float | None:
    if not claims:
        return None
    return round(sum(c.supported for c in claims) / len(claims), 3)


def render(ev: Evidence) -> str:
    summary = ev.summary
    if len(summary) > PROMPT_SUMMARY_CHARS:
        summary = summary[:PROMPT_SUMMARY_CHARS] + "\n... (truncated)"
    summary = wrap_untrusted(summary, ev.tool) if ev.untrusted else redact(summary)
    status = "" if ev.ok else " (FAILED or not recorded)"
    return f"[{ev.id}] {ev.tool} {ev.args}{status}\n{summary}"


def render_all(evidence: list[Evidence]) -> str:
    return "\n\n".join(render(e) for e in evidence) if evidence else "(no evidence yet)"
