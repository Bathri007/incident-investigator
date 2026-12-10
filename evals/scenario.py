"""Fault scenario model and loader.

Each file in evals/scenarios/ describes one fault: the Chaos Mesh object that
injects it, the alert we expect to see, and the ground-truth label used to
score the agent.
"""

from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator

SCENARIO_DIR = Path(__file__).parent / "scenarios"

CHAOS_API_VERSION = "chaos-mesh.org/v1alpha1"
DEMO_NAMESPACE = "otel-demo"


class FaultType(StrEnum):
    CPU_SATURATION = "cpu_saturation"
    POD_CRASH_LOOP = "pod_crash_loop"
    NETWORK_LATENCY = "network_latency"
    MEMORY_LEAK_OOM = "memory_leak_oom"
    BAD_CONFIG = "bad_config"
    BAD_DEPLOY = "bad_deploy"
    DEPENDENCY_DOWN = "dependency_down"


class GroundTruth(BaseModel):
    service: str
    fault_type: FaultType


class ExpectedAlert(BaseModel):
    alertname: str
    # The alert counts as "fired" if its service label is any of these.
    services: list[str] = Field(min_length=1)


class Timeouts(BaseModel):
    alert_seconds: int = Field(default=300, gt=0)


class Scenario(BaseModel):
    id: str
    title: str
    description: str
    ground_truth: GroundTruth
    expected_alert: ExpectedAlert
    timeouts: Timeouts = Timeouts()
    chaos: dict[str, Any]

    @field_validator("chaos")
    @classmethod
    def _check_chaos(cls, chaos: dict[str, Any]) -> dict[str, Any]:
        if chaos.get("apiVersion") != CHAOS_API_VERSION:
            raise ValueError(f"chaos.apiVersion must be {CHAOS_API_VERSION}")
        metadata = chaos.get("metadata") or {}
        if not metadata.get("name"):
            raise ValueError("chaos.metadata.name is required")
        if metadata.get("namespace") != DEMO_NAMESPACE:
            raise ValueError(f"chaos.metadata.namespace must be {DEMO_NAMESPACE}")
        return chaos

    @property
    def chaos_name(self) -> str:
        return self.chaos["metadata"]["name"]

    @property
    def chaos_kind(self) -> str:
        return self.chaos["kind"]

    def chaos_yaml(self) -> str:
        return yaml.safe_dump(self.chaos, sort_keys=False)


def load_scenario(path: Path) -> Scenario:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Scenario.model_validate(data)


def scenario_path(scenario_id: str) -> Path:
    return SCENARIO_DIR / f"{scenario_id}.yaml"


def load_by_id(scenario_id: str) -> Scenario:
    path = scenario_path(scenario_id)
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in SCENARIO_DIR.glob("*.yaml")))
        raise FileNotFoundError(f"No scenario '{scenario_id}'. Known scenarios: {known}")
    return load_scenario(path)


def load_all() -> list[Scenario]:
    return [load_scenario(p) for p in sorted(SCENARIO_DIR.glob("*.yaml"))]
