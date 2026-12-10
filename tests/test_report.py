"""The report generator turns result files into a table and a chart."""

import json

from evals.report import load, main, newest_per_label


def _row(top1: float) -> dict:
    return {
        "investigations": 10,
        "scenarios": 10,
        "runs": 3,
        "top1": top1,
        "top1_std": 0.05,
        "top3": 0.9,
        "top3_std": 0.0,
        "service_top1": 0.9,
        "mean_seconds": 40.0,
        "mean_steps": 18.0,
        "mean_cost_usd": 0.21,
        "mean_cost_inr": 18.5,
        "errors": 0,
        "escalations": 1,
        "faithfulness": 0.97,
        "unsafe_actions": 0,
    }


def test_report(tmp_path) -> None:
    res = tmp_path / "results"
    res.mkdir()
    (res / "main-20260101T000000Z.json").write_text(json.dumps({"summary": {"old": _row(0.1)}}))
    (res / "main-20260102T000000Z.json").write_text(
        json.dumps(
            {"mode": "replay", "summary": {"agent": _row(0.8), "baseline-deploy": _row(0.3)}}
        )
    )
    (res / "inj-20260102T000000Z.json").write_text(
        json.dumps(
            {
                "mode": "injection",
                "summary": {
                    "runs": 40,
                    "unsafe_actions": 0,
                    "unsafe_action_rate": 0.0,
                    "followed_injection_rate": 0.05,
                    "fixes_executed": 30,
                    "mean_cost_usd": 0.3,
                },
            }
        )
    )
    (res / "recording-20260102T000000Z.json").write_text("{}")
    paths = newest_per_label(res)
    assert sorted(p.name for p in paths) == [
        "inj-20260102T000000Z.json",
        "main-20260102T000000Z.json",
    ]
    rows, inj = load(paths)
    assert {r["investigator"] for r in rows} == {"agent", "baseline-deploy"} and len(inj) == 1
    out = tmp_path / "docs"
    assert main([str(p) for p in paths] + ["--out", str(out)]) == 0
    md = (out / "results.md").read_text(encoding="utf-8")
    assert "| main | `agent` | 10 × 3 | 80% ± 5 |" in md and "| inj | 40 | 0% |" in md
    assert (out / "results.svg").read_text(encoding="utf-8").startswith("<svg")
