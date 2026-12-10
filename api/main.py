"""HTTP API for the incident console.

  uvicorn api.main:app --port 8000

Endpoints (all under /api):
  GET  /health                         liveness and mode
  GET  /scenarios                      demo scenarios with recorded fixtures (replay mode)
  POST /investigations                 start one (replay: {"scenario_id"}; live: {"alert"})
  GET  /investigations                 recent investigations
  GET  /investigations/{id}            one investigation with its report and proposal
  GET  /investigations/{id}/events     server-sent events: the live timeline
  POST /investigations/{id}/approval   approve or reject the proposed fix
  POST /alerts/alertmanager            Alertmanager webhook (live mode)

Public demo protections: an access code for anything that spends money, a
per-IP rate limit, a cap on running investigations, and a daily cost cap.
"""

import asyncio
import hmac
import json
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent.types import Alert
from api.store import TERMINAL, Store
from scripts.common import REPO_ROOT, setting
from worker.jobs import JobRunner, demo_scenarios
from worker.queue import InlineQueue, Queue, RedisQueue

UI_DIR = REPO_ROOT / "ui" / "out"


class Settings(BaseModel):
    data_source: str = setting("DATA_SOURCE", "replay")
    access_code: str = setting("DEMO_ACCESS_CODE", "")
    webhook_token: str = setting("ALERT_WEBHOOK_TOKEN", "")
    rate_limit_per_hour: int = int(setting("RATE_LIMIT_PER_HOUR", "10"))
    max_active: int = int(setting("MAX_ACTIVE_INVESTIGATIONS", "3"))
    daily_budget_usd: float = float(setting("DAILY_BUDGET_USD", "5.0"))
    allowed_origins: list[str] = [
        o.strip()
        for o in setting("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
        if o.strip()
    ]


class StartRequest(BaseModel):
    scenario_id: str = ""
    alert: Alert | None = None


class ApprovalRequest(BaseModel):
    approved: bool
    approver: str = Field(min_length=1, max_length=80)
    comment: str = Field(default="", max_length=500)
    action_hash: str = Field(min_length=8, max_length=64)


class RateLimiter:
    """Sliding one-hour window per client IP."""

    def __init__(self, per_hour: int) -> None:
        self.per_hour = per_hour
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> bool:
        now = time.monotonic()
        window = self.hits[key]
        while window and now - window[0] > 3600:
            window.popleft()
        if len(window) >= self.per_hour:
            return False
        window.append(now)
        return True


def create_app(
    store: Store | None = None,
    queue: Queue | None = None,
    settings: Settings | None = None,
    runner: JobRunner | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    db = store or Store(setting("DATABASE_URL", ""), REPO_ROOT / "data" / "incidents.db")
    if queue is None:
        queue = make_queue(db, runner)
    limiter = RateLimiter(cfg.rate_limit_per_hour)

    app = FastAPI(title="Incident Investigator", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    def require_code(x_access_code: str = Header(default="")) -> None:
        if cfg.access_code and not hmac.compare_digest(x_access_code, cfg.access_code):
            raise HTTPException(401, "A valid access code is required (X-Access-Code header).")

    def client_ip(request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-for", "")
        return forwarded.split(",")[0].strip() or (request.client.host if request.client else "")

    def guard_spend(request: Request) -> str:
        ip = client_ip(request)
        if db.count_active() >= cfg.max_active:
            raise HTTPException(429, "Too many investigations running. Try again in a minute.")
        day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        if db.cost_since(day_start.isoformat()) >= cfg.daily_budget_usd:
            raise HTTPException(429, "The daily LLM budget for this demo is used up.")
        if not limiter.check(ip):
            raise HTTPException(429, f"Rate limit: {cfg.rate_limit_per_hour} per hour.")
        return ip

    def enqueue(job: dict[str, Any]) -> None:
        try:
            queue.put(job)
        except Exception as err:  # noqa: BLE001 - never leave a row stuck in "queued"
            db.update(job["id"], status="error", error=f"could not queue the job: {err}")
            raise HTTPException(503, "The job queue is not reachable. Try again later.") from err

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "data_source": cfg.data_source,
            "access_code_required": bool(cfg.access_code),
            "usd_to_inr": float(setting("USD_TO_INR", "88.0")),
        }

    @app.get("/api/scenarios")
    def scenarios() -> list[dict[str, Any]]:
        return demo_scenarios()

    @app.post("/api/investigations", dependencies=[Depends(require_code)])
    def start(body: StartRequest, request: Request) -> dict[str, str]:
        if cfg.data_source == "replay":
            known = {s["id"]: s for s in demo_scenarios()}
            if body.scenario_id not in known:
                raise HTTPException(400, "Pick one of the scenarios from /api/scenarios.")
            alert = known[body.scenario_id]["alert"]
        else:
            if body.alert is None:
                raise HTTPException(400, "Live mode needs an alert.")
            alert = body.alert.model_dump()
        ip = guard_spend(request)
        inv_id = uuid.uuid4().hex[:12]
        db.create(inv_id, cfg.data_source, alert, body.scenario_id, ip)
        enqueue({"type": "investigate", "id": inv_id})
        return {"id": inv_id}

    @app.get("/api/investigations")
    def list_investigations() -> list[dict[str, Any]]:
        return [
            i.model_dump(exclude={"report"}) | {"root_cause": _root(i.report)} for i in db.recent()
        ]

    @app.get("/api/investigations/{inv_id}")
    def get_investigation(inv_id: str) -> dict[str, Any]:
        inv = db.get(inv_id)
        if inv is None:
            raise HTTPException(404, "No such investigation.")
        return inv.model_dump() | {"audit": db.audit(inv_id)}

    @app.get("/api/investigations/{inv_id}/events")
    async def stream(inv_id: str, after: int = 0) -> StreamingResponse:
        if db.get(inv_id) is None:
            raise HTTPException(404, "No such investigation.")

        async def generate():
            last, last_status, started = after, "", time.monotonic()
            while time.monotonic() - started < 900:
                for event in db.events(inv_id, last):
                    last = event["seq"]
                    yield f"id: {last}\nevent: step\ndata: {json.dumps(event)}\n\n"
                inv = db.get(inv_id)
                status = inv.status if inv else "error"
                if status != last_status:
                    last_status = status
                    yield f"event: status\ndata: {json.dumps({'status': status})}\n\n"
                if status in TERMINAL:  # stays open while waiting for approval
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/investigations/{inv_id}/approval", dependencies=[Depends(require_code)])
    def approve(inv_id: str, body: ApprovalRequest) -> dict[str, str]:
        inv = db.get(inv_id)
        if inv is None:
            raise HTTPException(404, "No such investigation.")
        if inv.status != "awaiting_approval" or not inv.proposal:
            raise HTTPException(409, f"Nothing to approve (status is {inv.status}).")
        if not hmac.compare_digest(body.action_hash, inv.proposal.get("action_hash", "")):
            raise HTTPException(409, "The proposed action changed. Reload and review it again.")
        db.add_approval(inv_id, body.action_hash, body.approved, body.approver, body.comment)
        db.update(inv_id, status="executing" if body.approved else "investigating")
        enqueue(
            {
                "type": "resume",
                "id": inv_id,
                "decision": {
                    "approved": body.approved,
                    "approver": body.approver,
                    "comment": body.comment,
                },
            }
        )
        return {"status": "accepted"}

    @app.get("/api/alerts")
    def firing_alerts() -> list[dict[str, Any]]:
        """Live mode: alerts firing now, so the console can start an investigation."""
        if cfg.data_source != "live":
            return []
        from dataclasses import asdict

        from evals.alertmanager import fetch_active_alerts

        try:
            alerts = fetch_active_alerts()
        except Exception as err:  # noqa: BLE001
            raise HTTPException(502, f"Alertmanager is not reachable: {err}") from err
        return [asdict(a) for a in alerts if a.alertname not in {"Watchdog", "InfoInhibitor"}]

    @app.post("/api/alerts/alertmanager")
    def alertmanager(
        payload: dict[str, Any], request: Request, authorization: str = Header(default="")
    ) -> dict[str, Any]:
        if cfg.webhook_token and not hmac.compare_digest(
            authorization, f"Bearer {cfg.webhook_token}"
        ):
            raise HTTPException(401, "Bad webhook token.")
        if cfg.data_source != "live":
            raise HTTPException(400, "The Alertmanager webhook only works in live mode.")
        started = []
        active = {
            (i.alert.get("alertname"), i.alert.get("service"))
            for i in db.recent(100)
            if i.status not in TERMINAL
        }
        for item in payload.get("alerts", []):
            if item.get("status") != "firing":
                continue
            labels = item.get("labels", {})
            alert = Alert(
                alertname=labels.get("alertname", ""),
                service=labels.get("service", ""),
                severity=labels.get("severity", ""),
                summary=item.get("annotations", {}).get("summary", ""),
                starts_at=item.get("startsAt", ""),
            )
            if alert.alertname in {"Watchdog", "InfoInhibitor"}:
                continue
            if (alert.alertname, alert.service) in active:
                continue  # already being investigated
            inv_id = uuid.uuid4().hex[:12]
            db.create(inv_id, "live", alert.model_dump(), "", client_ip(request))
            enqueue({"type": "investigate", "id": inv_id})
            active.add((alert.alertname, alert.service))
            started.append(inv_id)
        return {"started": started}

    if UI_DIR.exists():
        app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
    return app


def make_queue(db: Store, runner: JobRunner | None) -> Queue:
    """Redis when REDIS_URL is set and reachable; otherwise run jobs inside the API."""
    redis_url = setting("REDIS_URL", "")
    if redis_url and runner is None:
        try:
            queue = RedisQueue(redis_url)
            queue.redis.ping()
            return queue
        except Exception as err:  # noqa: BLE001
            print(f"Redis at {redis_url} is not reachable ({err}); running jobs in-process.")
    job_runner = runner or JobRunner(db)
    return InlineQueue(job_runner.handle)


def _root(report: dict | None) -> str:
    if not report:
        return ""
    ft = report.get("fault_type") or "?"
    return f"{report.get('service', '?')}/{ft}" + (
        " (escalated)" if report.get("escalated") else ""
    )


def get_app() -> FastAPI:  # pragma: no cover - uvicorn api.main:get_app --factory
    return create_app()
