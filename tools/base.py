"""The tool interface shared by the live and replay backends.

The agent only ever talks to a ToolBackend. `DATA_SOURCE=live` gives it a
backend that queries the cluster; `DATA_SOURCE=replay` gives it one that reads
recorded fixtures. Agent code is identical in both modes.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from tools.models import (
    DeploysArgs,
    EventsArgs,
    NamespaceArgs,
    NoArgs,
    QueryMetricsArgs,
    SearchLogsArgs,
    ToolResult,
    TraceArgs,
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]

    def json_schema(self) -> dict[str, Any]:
        return self.args_model.model_json_schema()


READ_TOOLS: list[ToolSpec] = [
    ToolSpec(
        "query_metrics",
        "Run a PromQL query over a recent window. Returns per-series min/max/last and trend.",
        QueryMetricsArgs,
    ),
    ToolSpec(
        "search_logs",
        "Run a LogQL query and return matching log lines, grouped by repeated message.",
        SearchLogsArgs,
    ),
    ToolSpec(
        "find_slow_or_error_traces",
        "Find recent slow or failed traces for a service and show which spans were slow or failed.",
        TraceArgs,
    ),
    ToolSpec(
        "get_pod_status",
        "List pods with readiness, restarts and last termination reason. Unhealthy pods first.",
        NamespaceArgs,
    ),
    ToolSpec(
        "get_k8s_events",
        "List recent Kubernetes events (warnings first) in a namespace.",
        EventsArgs,
    ),
    ToolSpec(
        "get_recent_deploys",
        "List recent deployment rollouts with image and env changes compared to the previous one.",
        DeploysArgs,
    ),
    ToolSpec(
        "get_service_dependencies",
        "Show which services call which, built from recent traces.",
        NoArgs,
    ),
]

TOOLS_BY_NAME = {spec.name: spec for spec in READ_TOOLS}


class ToolBackend(ABC):
    """One implementation per data source. Methods map 1:1 to READ_TOOLS."""

    @abstractmethod
    def query_metrics(self, args: QueryMetricsArgs) -> ToolResult: ...

    @abstractmethod
    def search_logs(self, args: SearchLogsArgs) -> ToolResult: ...

    @abstractmethod
    def find_slow_or_error_traces(self, args: TraceArgs) -> ToolResult: ...

    @abstractmethod
    def get_pod_status(self, args: NamespaceArgs) -> ToolResult: ...

    @abstractmethod
    def get_k8s_events(self, args: EventsArgs) -> ToolResult: ...

    @abstractmethod
    def get_recent_deploys(self, args: DeploysArgs) -> ToolResult: ...

    @abstractmethod
    def get_service_dependencies(self, args: NoArgs) -> ToolResult: ...

    def call(self, tool: str, raw_args: dict[str, Any] | None = None) -> ToolResult:
        """Validate arguments and run a tool by name. Never raises: errors become ok=False."""
        raw_args = raw_args or {}
        spec = TOOLS_BY_NAME.get(tool)
        if spec is None:
            return error_result(tool, raw_args, f"Unknown tool '{tool}'.")
        try:
            args = spec.args_model.model_validate(raw_args)
        except ValidationError as err:
            return error_result(tool, raw_args, f"Invalid arguments: {err.errors()[0]['msg']}")
        try:
            return getattr(self, tool)(args)
        except Exception as err:  # noqa: BLE001 - a failed tool call is a result, not a crash
            return error_result(tool, args.model_dump(), f"{type(err).__name__}: {err}")


def error_result(tool: str, args: dict[str, Any], message: str) -> ToolResult:
    return ToolResult(tool=tool, args=args, summary=f"ERROR: {message}", ok=False)
