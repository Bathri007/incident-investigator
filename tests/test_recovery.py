"""The live recovery eval, run offline: replay data, fake LLM, simulated kubectl."""

import json

import agent.llm
import evals.harness as harness
import tools.factory
import tools.write
import worker.jobs
from agent.types import Alert
from evals.scenario import load_by_id
from tests.test_agent import fixture
from tests.test_api import scripted
from tools.replay.backend import ReplayBackend


def test_recovery_counts_cleared_alerts(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(harness, "RESULTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(tools.factory, "live_backend", lambda: ReplayBackend(fixture()))
    monkeypatch.setattr(agent.llm, "get_llm", scripted)
    monkeypatch.setattr(tools.write, "KubectlWriteBackend", tools.write.SimulatedWriteBackend)
    monkeypatch.setattr(worker.jobs, "confirm_alert_cleared", lambda alert, timeout: True)
    monkeypatch.setattr(
        harness,
        "run_fault",
        lambda scenario, fn: fn(Alert(alertname="HighErrorRate", service="frontend"), "r1"),
    )
    saved = {}
    monkeypatch.setattr(
        harness, "save_json", lambda label, payload: saved.update(payload) or tmp_path / "x.json"
    )

    assert harness.cmd_recovery([load_by_id("bad-config-cart")], "t") == 0
    row = saved["rows"][0]
    assert row["correct"] and row["executed"] == 1 and row["status"] == "resolved"
    assert saved["summary"]["recovery_rate"] == 1.0
    json.dumps(saved)  # result file must be JSON-serialisable
