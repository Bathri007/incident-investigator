"""Fault scenario model and loader.

Each file in evals/scenarios/ describes one fault: how to inject it, the alert we
expect to see, and the ground-truth label used to score the agent.

Three kinds of fault:
- chaos: a Chaos Mesh object (CPU stress, network delay, pod kills, ...)
- flag:  an OpenTelemetry Demo feature flag that turns on a built-in failure
- patch: a change to a Deployment (bad config, bad image, low memory limit)
"""

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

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
    APP_ERROR = "app_error"


class ChaosFault(BaseModel):
    type: Literal["chaos"]
    manifest: dict[str, Any]

    @field_validator("manifest")
    @classmethod
    def _check_manifest(cls, manifest: dict[str, Any]) -> dict[str, Any]:
        if manifest.get("apiVersion") != CHAOS_API_VERSION:
            raise ValueError(f"manifest.apiVersion must be {CHAOS_API_VERSION}")
        metadata = manifest.get("metadata") or {}
        if not metadata.get("name"):
            raise ValueError("manifest.metadata.name is required")
        if metadata.get("namespace") != DEMO_NAMESPACE:
            raise ValueError(f"manifest.metadata.namespace must be {DEMO_NAMESPACE}")
        return manifest

    @property
    def name(self) -> str:
        return self.manifest["metadata"]["name"]

    @property
    def kind(self) -> str:
        return self.manifest["kind"]

    def target_labels(self) -> dict[str, str]:
        spec = self.manifest["spec"]
        # A Schedule wraps the real chaos spec one level down (e.g. spec.podChaos).
        if self.kind == "Schedule":
            spec = next(v for k, v in spec.items() if k.endswith("Chaos"))
        return spec["selector"]["labelSelectors"]

    def describe(self) -> str:
        return f"{self.kind}/{self.name}"


class FlagFault(BaseModel):
    type: Literal["flag"]
    flag: str = Field(min_length=1)
    variant: str = Field(min_length=1)
    off_variant: str = "off"

    def describe(self) -> str:
        return f"feature flag {self.flag}={self.variant}"


class PatchFault(BaseModel):
    type: Literal["patch"]
    deployment: str = Field(min_length=1)
    # Strategic merge patch applied to the Deployment; undone with `kubectl rollout undo`.
    patch: dict[str, Any]

    def describe(self) -> str:
        return f"patch of deployment/{self.deployment}"


Fault = Annotated[ChaosFault | FlagFault | PatchFault, Field(discriminator="type")]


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
    fault: Fault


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
