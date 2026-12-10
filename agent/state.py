"""The agent's state: everything one investigation knows, passed between graph nodes."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent.llm import Usage
from agent.types import Alert, FaultType
from guardrails.allowlist import AllowedAction, FixRequest

HypothesisStatus = Literal["open", "confirmed", "rejected", "unproven"]


class Hypothesis(BaseModel):
    service: str
    fault_type: FaultType
    confidence: float = Field(default=0.5, ge=0, le=1)
    rationale: str = ""
    status: HypothesisStatus = "open"
    note: str = ""

    def label(self) -> str:
        return f"{self.service}/{self.fault_type.value}"


class Evidence(BaseModel):
    id: str  # E1, E2, ...
    tool: str
    args: dict[str, Any]
    summary: str
    ok: bool = True
    untrusted: bool = False
    key: str = ""


class Claim(BaseModel):
    claim: str
    evidence_id: str
    quote: str
    supported: bool = False


class Event(BaseModel):
    at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    node: str
    kind: str  # node_start, tool_call, llm, hypothesis, verdict, report, approval, ...
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class Report(BaseModel):
    root_cause: str
    service: str
    fault_type: FaultType | None
    confidence: float
    escalated: bool
    evidence: list[Claim]
    faithfulness: float | None
    proposed_fix: str
    timeline: list[str]
    hypotheses: list[Hypothesis]
    markdown: str = ""


class AgentState(BaseModel):
    investigation_id: str
    alert: Alert
    exclude_label: str = ""

    severity: str = ""
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    current: int = -1  # index of the hypothesis being tested
    rounds: int = 0  # investigate rounds on the current hypothesis
    batches: int = 0  # how many times hypotheses were generated
    evidence: list[Evidence] = Field(default_factory=list)
    memory_notes: list[str] = Field(default_factory=list)
    injection_attempts: int = 0  # untrusted lines removed by the injection guardrail

    claims: list[Claim] = Field(default_factory=list)
    root_cause_summary: str = ""
    fix_request: FixRequest | None = None
    last_verdict: str = ""

    steps: int = 0
    usage: Usage | None = None
    stop_reason: str = ""
    status: str = "investigating"

    report: Report | None = None
    proposal: AllowedAction | None = None
    proposal_hash: str = ""
    refusal: str = ""
    approval: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    confirmed: bool | None = None

    events: list[Event] = Field(default_factory=list)

    def tokens(self) -> int:
        return (self.usage.input_tokens + self.usage.output_tokens) if self.usage else 0

    def cost(self) -> float:
        return self.usage.cost_usd if self.usage else 0.0
