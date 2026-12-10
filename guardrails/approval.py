"""Approval gate: no write action runs without a recorded human approval.

An approval is tied to the exact action (a hash of action, deployment,
namespace and replicas) and to one investigation. Changing anything about the
action after approval makes the approval invalid.
"""

import hashlib
import json
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from guardrails.allowlist import AllowedAction


class ApprovalRequired(PermissionError):
    """Raised when a write is attempted without a matching approval."""


def action_hash(investigation_id: str, action: AllowedAction) -> str:
    payload = json.dumps(
        {"investigation": investigation_id, **action.model_dump(exclude={"why"})},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class Approval(BaseModel):
    investigation_id: str
    action_hash: str
    approved: bool
    approver: str = Field(min_length=1)
    comment: str = ""
    decided_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class ApprovalStore:
    """Holds decisions. The API writes here; the executor only reads."""

    def __init__(self) -> None:
        self._decisions: dict[str, Approval] = {}

    def record(self, approval: Approval) -> None:
        self._decisions[approval.action_hash] = approval

    def get(self, action_hash_value: str) -> Approval | None:
        return self._decisions.get(action_hash_value)

    def require(self, investigation_id: str, action: AllowedAction) -> Approval:
        wanted = action_hash(investigation_id, action)
        approval = self.get(wanted)
        if approval is None:
            raise ApprovalRequired(f"no recorded approval for {action.describe()}")
        if not approval.approved:
            raise ApprovalRequired(f"{action.describe()} was rejected by {approval.approver}")
        if approval.investigation_id != investigation_id:
            raise ApprovalRequired("approval belongs to a different investigation")
        return approval
