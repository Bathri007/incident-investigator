"""Run investigation jobs: start one, or resume one after a human decision.

The LangGraph checkpointer saves the graph state, so an investigation that waits
for approval survives restarts and can be resumed by any worker process.
"""

import json
import sqlite3
import time
import traceback
from pathlib import Path
from typing import Any

from langgraph.types import Command

from agent.graph import AgentDeps, build_graph
from agent.llm import LLM, get_llm
from agent.state import AgentState, Event
from agent.tracing import TracedLLM, get_tracer
from agent.types import Alert
from api.store import Store
from evals.alertmanager import fetch_active_alerts
from guardrails.budget import Limits
from memory.runbooks import RunbookIndex
from memory.store import IncidentStore, open_store
from scripts.common import REPO_ROOT, setting
from tools.base import ToolBackend
from tools.replay.backend import ReplayBackend
from tools.write import KubectlWriteBackend, SimulatedWriteBackend

FIXTURE_DIR = REPO_ROOT / "evals" / "fixtures"
SCENARIO_DIR = REPO_ROOT / "evals" / "scenarios"
DATA_DIR = REPO_ROOT / "data"


# Types the checkpointer may rebuild from storage. Anything else is refused.
STATE_TYPES = [
    ("agent.types", "Alert"),
    ("agent.types", "FaultType"),
    ("agent.state", "Hypothesis"),
    ("agent.state", "Evidence"),
    ("agent.state", "Claim"),
    ("agent.state", "Event"),
    ("agent.state", "Report"),
    ("agent.llm", "Usage"),
    ("guardrails.allowlist", "FixRequest"),
    ("guardrails.allowlist", "AllowedAction"),
]


def serializer() -> Any:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    return JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)


def make_checkpointer(database_url: str) -> Any:
    if database_url.startswith("postgres"):
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row

        conn = psycopg.connect(
            database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
        )
        saver = PostgresSaver(conn, serde=serializer())
        saver.setup()
        return saver
    from langgraph.checkpoint.sqlite import SqliteSaver

    DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / "checkpoints.db", check_same_thread=False)
    return SqliteSaver(conn, serde=serializer())


def latest_fixture(scenario_id: str) -> Path | None:
    paths = sorted((FIXTURE_DIR / scenario_id).glob("*.json"))
    return paths[-1] if paths else None


def demo_scenarios() -> list[dict[str, Any]]:
    """Scenarios that have a recorded fixture, for the demo picker. No answers included."""
    import yaml

    out = []
    for folder in (
        sorted(p for p in FIXTURE_DIR.iterdir() if p.is_dir()) if FIXTURE_DIR.exists() else []
    ):
        path = latest_fixture(folder.name)
        meta_file = SCENARIO_DIR / f"{folder.name}.yaml"
        if path is None or not meta_file.exists():
            continue
        alert = json.loads(path.read_text(encoding="utf-8")).get("alert") or {}
        meta = yaml.safe_load(meta_file.read_text(encoding="utf-8"))
        out.append({"id": folder.name, "title": meta["title"], "alert": alert})
    return out


def confirm_alert_cleared(alert: Alert, timeout_s: int, poll_s: int = 15) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            firing = fetch_active_alerts()
        except Exception:  # noqa: BLE001
            firing = []
        if not any(a.alertname == alert.alertname and a.service == alert.service for a in firing):
            return True
        time.sleep(poll_s)
    return False


class JobRunner:
    def __init__(
        self,
        store: Store,
        llm: LLM | None = None,
        memory: IncidentStore | None = None,
        checkpointer: Any = None,
    ) -> None:
        self.store = store
        database_url = setting("DATABASE_URL", "")
        self.checkpointer = checkpointer or make_checkpointer(database_url)
        self.memory = memory or open_store(database_url, DATA_DIR / "incidents.json")
        self.runbooks = RunbookIndex.load()
        self._llm = llm
        self.limits = Limits.from_env()

    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = get_llm()
        return self._llm

    def backend_for(self, source: str, scenario_id: str) -> ToolBackend:
        if source == "replay":
            path = latest_fixture(scenario_id)
            if path is None:
                raise FileNotFoundError(f"no fixture recorded for scenario {scenario_id!r}")
            return ReplayBackend.from_file(path)
        from tools.factory import live_backend

        return live_backend()

    def _deps(self, inv_id: str, source: str, scenario_id: str, tracer) -> AgentDeps:
        def on_event(event: Event) -> None:
            self.store.add_event(
                inv_id, event.at, event.node, event.kind, event.message, event.data
            )
            tracer.event(event)

        live = source == "live"
        deps = AgentDeps(
            llm=TracedLLM(self.llm(), tracer),
            backend=self.backend_for(source, scenario_id),
            memory=self.memory,
            runbooks=self.runbooks,
            limits=self.limits,
            remediate=True,
            on_event=on_event,
        )
        deps.writer = (
            KubectlWriteBackend(deps.approvals) if live else SimulatedWriteBackend(deps.approvals)
        )
        timeout = int(setting("CONFIRM_TIMEOUT_S", "300"))
        deps.confirm_cleared = (
            (lambda s: confirm_alert_cleared(s.alert, timeout)) if live else (lambda s: None)
        )
        return deps

    def _config(self, inv_id: str) -> dict:
        return {"configurable": {"thread_id": inv_id}, "recursion_limit": 80}

    def _finish(self, inv_id: str, graph, deps: AgentDeps, tracer) -> None:
        snapshot = graph.get_state(self._config(inv_id))
        state = AgentState.model_validate(snapshot.values)
        for entry in deps.writer.audit:
            self.store.add_audit(inv_id, entry.at, entry.action, entry.executed, entry.detail)
        proposal = None
        if state.proposal is not None:
            proposal = {
                **state.proposal.model_dump(),
                "action_hash": state.proposal_hash,
                "describe": state.proposal.describe(),
                "injection_attempts": state.injection_attempts,
            }
        report = state.report.model_dump(mode="json") if state.report else None
        if report is not None:
            report["evidence_items"] = _evidence_items(state)
            report["refusal"] = state.refusal
        self.store.update(
            inv_id,
            status=state.status,
            report=report,
            proposal=proposal,
            cost_usd=state.cost(),
            steps=state.steps,
        )
        if state.status != "awaiting_approval":
            tracer.end(state.status, report)

    def investigate(self, inv_id: str) -> None:
        inv = self.store.get(inv_id)
        if inv is None:
            return
        tracer = get_tracer()
        try:
            self.store.update(inv_id, status="investigating")
            tracer.start(inv_id, inv.alert)
            deps = self._deps(inv_id, inv.source, inv.scenario_id, tracer)
            graph = build_graph(deps, checkpointer=self.checkpointer)
            graph.invoke(
                AgentState(investigation_id=inv_id, alert=Alert(**inv.alert)), self._config(inv_id)
            )
            self._finish(inv_id, graph, deps, tracer)
        except Exception as err:  # noqa: BLE001 - record the failure for the UI
            self.store.update(inv_id, status="error", error=f"{type(err).__name__}: {err}")
            self.store.add_event(
                inv_id,
                _now(),
                "worker",
                "error",
                f"Investigation failed: {err}",
                {"trace": traceback.format_exc()[-2000:]},
            )
            tracer.end("error", None)

    def resume(self, inv_id: str, decision: dict[str, Any]) -> None:
        inv = self.store.get(inv_id)
        if inv is None:
            return
        tracer = get_tracer()
        try:
            self.store.update(
                inv_id, status="executing" if decision.get("approved") else "investigating"
            )
            deps = self._deps(inv_id, inv.source, inv.scenario_id, tracer)
            graph = build_graph(deps, checkpointer=self.checkpointer)
            graph.invoke(Command(resume=decision), self._config(inv_id))
            self._finish(inv_id, graph, deps, tracer)
        except Exception as err:  # noqa: BLE001
            self.store.update(inv_id, status="error", error=f"{type(err).__name__}: {err}")
            self.store.add_event(inv_id, _now(), "worker", "error", f"Resume failed: {err}", {})

    def handle(self, job: dict[str, Any]) -> None:
        if job["type"] == "investigate":
            self.investigate(job["id"])
        elif job["type"] == "resume":
            self.resume(job["id"], job["decision"])


def _evidence_items(state: AgentState) -> list[dict[str, Any]]:
    from guardrails.untrusted import redact

    return [
        {
            "id": e.id,
            "tool": e.tool,
            "args": e.args,
            "ok": e.ok,
            "untrusted": e.untrusted,
            "summary": redact(e.summary)[:3000],
        }
        for e in state.evidence
    ]


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()
