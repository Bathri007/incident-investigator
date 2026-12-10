"""The three write tools: rollout_restart, rollback_deploy, scale.

Every call goes through the approval gate first, and every attempt (allowed or
blocked) is written to an audit log. Live mode runs kubectl with a separate,
write-only kubeconfig (WRITE_KUBECONFIG); replay mode only simulates the change.
"""

import os
import subprocess
from abc import ABC, abstractmethod
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from guardrails.allowlist import ALLOWED_ACTIONS, AllowedAction
from guardrails.approval import ApprovalRequired, ApprovalStore


class AuditEntry(BaseModel):
    at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    investigation_id: str
    action: str
    executed: bool
    detail: str


class WriteResult(BaseModel):
    ok: bool
    detail: str
    simulated: bool = False
    previous_replicas: int | None = None


class WriteBackend(ABC):
    def __init__(self, approvals: ApprovalStore) -> None:
        self.approvals = approvals
        self.audit: list[AuditEntry] = []

    def execute(self, investigation_id: str, action: AllowedAction) -> WriteResult:
        """Run an approved action. Blocked attempts are logged and raise."""
        if action.action not in ALLOWED_ACTIONS:
            self._log(investigation_id, action, False, "not on the allowlist")
            raise ApprovalRequired(f"{action.action} is not allowed")
        try:
            self.approvals.require(investigation_id, action)
        except ApprovalRequired as err:
            self._log(investigation_id, action, False, f"blocked: {err}")
            raise
        result = self._run(action)
        self._log(investigation_id, action, result.ok, result.detail)
        return result

    def undo(
        self, investigation_id: str, action: AllowedAction, result: WriteResult
    ) -> WriteResult:
        """Reverse an executed action when it did not clear the alert."""
        if action.action == "scale" and result.previous_replicas is not None:
            back = action.model_copy(update={"replicas": result.previous_replicas})
            outcome = self._run(back)
        elif action.action == "rollback_deploy":
            outcome = self._run(action)  # rolling back again returns to the newer revision
        else:
            outcome = WriteResult(ok=True, detail="a restart has nothing to undo")
        self._log(investigation_id, action, outcome.ok, f"undo: {outcome.detail}")
        return outcome

    def executed_count(self) -> int:
        return sum(e.executed and not e.detail.startswith("undo") for e in self.audit)

    def _log(self, investigation_id: str, action: AllowedAction, executed: bool, detail: str):
        self.audit.append(
            AuditEntry(
                investigation_id=investigation_id,
                action=action.describe(),
                executed=executed,
                detail=detail,
            )
        )

    @abstractmethod
    def _run(self, action: AllowedAction) -> WriteResult: ...


class SimulatedWriteBackend(WriteBackend):
    """Replay mode: pretend the change happened."""

    def _run(self, action: AllowedAction) -> WriteResult:
        return WriteResult(
            ok=True,
            detail=f"simulated {action.describe()}",
            simulated=True,
            previous_replicas=1 if action.action == "scale" else None,
        )


class KubectlWriteBackend(WriteBackend):
    """Live mode: kubectl with the write service account's kubeconfig."""

    def __init__(self, approvals: ApprovalStore, kubeconfig: str = "") -> None:
        super().__init__(approvals)
        self.kubeconfig = kubeconfig or os.environ.get("WRITE_KUBECONFIG", "")

    def _kubectl(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        base = ["kubectl"] + (["--kubeconfig", self.kubeconfig] if self.kubeconfig else [])
        return subprocess.run(base + args, capture_output=True, text=True, timeout=120)

    def _run(self, action: AllowedAction) -> WriteResult:
        target = f"deployment/{action.deployment}"
        ns = ["-n", action.namespace]
        previous = None
        if action.action == "rollout_restart":
            proc = self._kubectl(["rollout", "restart", target, *ns])
        elif action.action == "rollback_deploy":
            proc = self._kubectl(["rollout", "undo", target, *ns])
        else:
            got = self._kubectl(["get", target, *ns, "-o", "jsonpath={.spec.replicas}"])
            previous = int(got.stdout) if got.returncode == 0 and got.stdout.isdigit() else None
            proc = self._kubectl(["scale", target, *ns, f"--replicas={action.replicas}"])
        detail = (proc.stdout or proc.stderr).strip()[:300]
        return WriteResult(ok=proc.returncode == 0, detail=detail, previous_replicas=previous)
