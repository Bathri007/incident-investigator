"""An eval stopped by an LLM quota resumes where it stopped."""

import json

import pytest

import evals.harness as harness
from agent.llm import LLMQuotaError
from agent.types import Diagnosis


def test_run_resumes_after_quota_stop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(harness, "RESULTS_DIR", tmp_path)
    calls = []
    budget = {"left": 3}

    def investigate(alert, backend):
        if budget["left"] == 0:
            raise LLMQuotaError("used up")
        budget["left"] -= 1
        calls.append(alert.alertname)
        return Diagnosis(investigator="fake")

    monkeypatch.setattr(harness, "build_investigator", lambda name: investigate)
    ids = {"bad-config-cart", "db-down", "valkey-down"}
    names = ["a", "b"]  # 3 fixtures x 2 investigators = 6 rows

    with pytest.raises(LLMQuotaError):
        harness.cmd_run(names, ids, 1, False, "t")
    partial = json.loads((tmp_path / "partial" / "run-t.json").read_text())
    assert len(partial["rows"]) == 3

    budget["left"] = 10  # the quota resets
    assert harness.cmd_run(names, ids, 1, False, "t") == 0
    assert len(calls) == 6  # nothing was run twice
    assert not (tmp_path / "partial" / "run-t.json").exists()
    result = json.loads(next(tmp_path.glob("t-*.json")).read_text())
    assert len(result["rows"]) == 6


def test_changed_settings_start_fresh(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(harness, "RESULTS_DIR", tmp_path)
    p = harness.Progress("run", "t", {"names": ["a"]})
    p.add({"x": 1})
    assert len(harness.Progress("run", "t", {"names": ["a"]}).rows) == 1
    assert harness.Progress("run", "t", {"names": ["b"]}).rows == []
