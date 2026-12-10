"""Record a fixture: the results of every standard tool call while a fault is active.

Fixtures make replay mode possible: the public demo and CI run the agent
against these files instead of a live cluster.
"""

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.scenario import Scenario
from guardrails.untrusted import redact
from tools.base import ToolBackend
from tools.catalog import standard_calls

FIXTURE_DIR = Path(__file__).parent / "fixtures"


def record_fixture(
    backend: ToolBackend, scenario: Scenario, run_id: str, alert: dict[str, Any] | None
) -> dict[str, Any]:
    started = time.monotonic()
    results = [backend.call(tool, args) for tool, args in standard_calls()]
    return {
        "scenario_id": scenario.id,
        "run_id": run_id,
        "recorded_at": datetime.now(UTC).isoformat(),
        "record_seconds": round(time.monotonic() - started, 1),
        "alert": alert,
        "ground_truth": scenario.ground_truth.model_dump(mode="json"),
        "failed_calls": sum(not r.ok for r in results),
        "calls": [redact_call(r.model_dump(mode="json")) for r in results],
    }


def redact_call(call: dict[str, Any]) -> dict[str, Any]:
    """Remove secrets and personal data from a recorded result before it is saved.

    Fixtures are committed and shipped in the public demo, so they must be clean.
    The call arguments are left alone: replay looks results up by them.
    """
    return {k: v if k in {"tool", "args"} else _redact_value(v) for k, v in call.items()}


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _redact_value(v) for k, v in value.items()}
    return value


def redact_saved_fixtures() -> int:
    """Re-run redaction over fixtures already on disk. Returns how many changed."""
    changed = 0
    for path in list_fixtures():
        fixture = json.loads(path.read_text(encoding="utf-8"))
        clean = fixture | {"calls": [redact_call(c) for c in fixture["calls"]]}
        if clean != fixture:
            save_fixture(clean)
            changed += 1
    return changed


def fixture_path(scenario_id: str, run_id: str) -> Path:
    return FIXTURE_DIR / scenario_id / f"{run_id}.json"


def save_fixture(fixture: dict[str, Any]) -> Path:
    path = fixture_path(fixture["scenario_id"], fixture["run_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fixture, separators=(",", ":")) + "\n", encoding="utf-8")
    return path


def list_fixtures(scenario_id: str | None = None) -> list[Path]:
    pattern = f"{scenario_id}/*.json" if scenario_id else "*/*.json"
    return sorted(FIXTURE_DIR.glob(pattern))
