"""Types shared by the agent, the baselines and the eval harness."""

from enum import StrEnum

from pydantic import BaseModel, Field

from agent.llm import Usage


class FaultType(StrEnum):
    CPU_SATURATION = "cpu_saturation"
    POD_CRASH_LOOP = "pod_crash_loop"
    NETWORK_LATENCY = "network_latency"
    MEMORY_LEAK_OOM = "memory_leak_oom"
    BAD_CONFIG = "bad_config"
    BAD_DEPLOY = "bad_deploy"
    DEPENDENCY_DOWN = "dependency_down"
    APP_ERROR = "app_error"


FAULT_TYPE_HELP = {
    FaultType.CPU_SATURATION: "a container uses too much CPU, so it and its callers slow down",
    FaultType.POD_CRASH_LOOP: "pods keep dying and restarting (killed or exiting)",
    FaultType.NETWORK_LATENCY: "network traffic to or from a service is delayed",
    FaultType.MEMORY_LEAK_OOM: "memory grows until the container is OOMKilled",
    FaultType.BAD_CONFIG: "a config or env var change breaks a service",
    FaultType.BAD_DEPLOY: "a new image or code version is broken (crashes, wrong binary)",
    FaultType.DEPENDENCY_DOWN: "a database, cache or other dependency is unavailable",
    FaultType.APP_ERROR: "the application itself returns errors (bug or failing feature)",
}


class Alert(BaseModel):
    alertname: str
    service: str = ""
    severity: str = ""
    summary: str = ""
    starts_at: str = ""


class Candidate(BaseModel):
    """One ranked guess at the root cause."""

    service: str
    fault_type: FaultType
    confidence: float = Field(default=0.5, ge=0, le=1)
    reason: str = ""


class Diagnosis(BaseModel):
    """What an investigator returns. Candidates are ranked, best first."""

    investigator: str
    candidates: list[Candidate] = Field(default_factory=list)
    steps: int = 0  # tool calls made
    seconds: float = 0.0
    usage: Usage | None = None
    escalated: bool = False
    error: str = ""
    report: dict | None = None
