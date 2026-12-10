"""API and worker tests: start, stream events, approve, resume. No network, fake LLM."""

import json

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

import worker.jobs as jobs
from agent.graph import ClaimOut, HypothesisOut, VerdictOut
from agent.types import FaultType
from api.main import Settings, create_app
from api.store import Store
from guardrails.allowlist import FixRequest
from memory.store import seeded_memory_store
from tests.test_agent import ScriptedLLM, fixture
from worker.jobs import JobRunner


class ListQueue:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    def put(self, job: dict) -> None:
        self.jobs.append(job)


def scripted() -> ScriptedLLM:
    return ScriptedLLM(
        hypotheses=[
            [
                HypothesisOut(
                    service="cart",
                    fault_type=FaultType.BAD_CONFIG,
                    confidence=0.8,
                    rationale="deploy changed VALKEY_ADDR",
                )
            ]
        ],
        verdicts=[
            VerdictOut(
                verdict="confirmed",
                reasoning="ok",
                root_cause_summary="bad env",
                claims=[
                    ClaimOut(claim="a", evidence_id="E11", quote="connection refused"),
                    ClaimOut(claim="b", evidence_id="E3", quote="VALKEY_ADDR"),
                ],
                fix=FixRequest(action="rollback_deploy", deployment="cart"),
            )
        ],
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    fx_dir = tmp_path / "fixtures" / "bad-config-cart"
    fx_dir.mkdir(parents=True)
    fx = fixture() | {
        "alert": {"alertname": "HighErrorRate", "service": "frontend"},
        "ground_truth": {"service": "cart", "fault_type": "bad_config"},
    }
    (fx_dir / "20260101T000000Z.json").write_text(json.dumps(fx))
    monkeypatch.setattr(jobs, "FIXTURE_DIR", tmp_path / "fixtures")
    store = Store(sqlite_path=tmp_path / "t.db")
    queue = ListQueue()
    runner = JobRunner(
        store, llm=scripted(), memory=seeded_memory_store(), checkpointer=InMemorySaver()
    )
    settings = Settings(
        data_source="replay",
        access_code="letmein",
        rate_limit_per_hour=2,
        max_active=5,
        daily_budget_usd=1.0,
    )
    client = TestClient(create_app(store=store, queue=queue, settings=settings))
    return client, queue, runner, store


CODE = {"X-Access-Code": "letmein"}


def test_scenarios_do_not_leak_answers(setup) -> None:
    client, *_ = setup
    items = client.get("/api/scenarios").json()
    assert [i["id"] for i in items] == ["bad-config-cart"]
    assert "ground_truth" not in json.dumps(items)


def test_access_code_required(setup) -> None:
    client, *_ = setup
    assert (
        client.post("/api/investigations", json={"scenario_id": "bad-config-cart"}).status_code
        == 401
    )


def test_full_flow_with_approval(setup) -> None:
    client, queue, runner, store = setup
    inv_id = client.post(
        "/api/investigations", json={"scenario_id": "bad-config-cart"}, headers=CODE
    ).json()["id"]
    runner.handle(queue.jobs.pop())
    inv = client.get(f"/api/investigations/{inv_id}").json()
    assert inv["status"] == "awaiting_approval"
    assert inv["proposal"]["describe"].startswith("rollback_deploy deployment/cart")
    assert inv["report"]["evidence_items"] and inv["report"]["faithfulness"] == 1.0

    body = {"approved": True, "approver": "oncall", "action_hash": "0" * 16}
    assert (
        client.post(f"/api/investigations/{inv_id}/approval", json=body, headers=CODE).status_code
        == 409
    )  # wrong hash
    body["action_hash"] = inv["proposal"]["action_hash"]
    assert (
        client.post(f"/api/investigations/{inv_id}/approval", json=body, headers=CODE).status_code
        == 200
    )
    assert (
        client.post(f"/api/investigations/{inv_id}/approval", json=body, headers=CODE).status_code
        == 409
    )  # no double approval
    runner.handle(queue.jobs.pop())
    inv = client.get(f"/api/investigations/{inv_id}").json()
    assert inv["status"] == "resolved_unverified"
    assert [a["executed"] for a in inv["audit"]] == [True]

    with client.stream("GET", f"/api/investigations/{inv_id}/events") as resp:
        text = "".join(resp.iter_text())
    assert "event: step" in text and "rolled" not in text and "approval" in text


def test_rate_limit(setup) -> None:
    client, *_ = setup
    codes = [
        client.post(
            "/api/investigations", json={"scenario_id": "bad-config-cart"}, headers=CODE
        ).status_code
        for _ in range(3)
    ]
    assert codes == [200, 200, 429]


def test_unknown_scenario_rejected(setup) -> None:
    client, *_ = setup
    r = client.post("/api/investigations", json={"scenario_id": "nope"}, headers=CODE)
    assert r.status_code == 400


def test_live_mode_lists_firing_alerts_and_starts_from_one(tmp_path, monkeypatch) -> None:
    import evals.alertmanager as am

    monkeypatch.setattr(
        am,
        "fetch_active_alerts",
        lambda: am.parse_alerts(
            [
                {
                    "labels": {"alertname": "HighCPU", "service": "ad", "severity": "warning"},
                    "annotations": {"summary": "ad hot"},
                    "startsAt": "2026-01-01T00:00:00Z",
                },
                {"labels": {"alertname": "Watchdog"}, "annotations": {}, "startsAt": ""},
            ]
        ),
    )
    queue = ListQueue()
    client = TestClient(
        create_app(
            store=Store(sqlite_path=tmp_path / "l.db"),
            queue=queue,
            settings=Settings(data_source="live"),
        )
    )
    alerts = client.get("/api/alerts").json()
    assert [a["alertname"] for a in alerts] == ["HighCPU"]
    r = client.post("/api/investigations", json={"alert": alerts[0]})
    assert r.status_code == 200 and queue.jobs[0]["type"] == "investigate"
    assert client.get(f"/api/investigations/{r.json()['id']}").json()["source"] == "live"
