"""Replay backend: answers tool calls from a recorded fixture file.

A fixture holds the results of many tool calls made against the live cluster
while a fault was active (see evals/recorder.py). A call is answered when the
same tool was recorded with the same arguments (whitespace in queries ignored).
Otherwise the backend says so and lists what was recorded for that tool, so the
agent can pick a recorded query instead.
"""

import json
from pathlib import Path
from typing import Any

from tools.base import ToolBackend
from tools.models import (
    DeploysArgs,
    EventsArgs,
    NamespaceArgs,
    NoArgs,
    QueryMetricsArgs,
    SearchLogsArgs,
    ToolResult,
    TraceArgs,
    call_key,
)

MAX_SUGGESTIONS = 12


class ReplayBackend(ToolBackend):
    def __init__(self, fixture: dict[str, Any]) -> None:
        self.fixture = fixture
        self.results: dict[str, ToolResult] = {}
        for raw in fixture.get("calls", []):
            result = ToolResult.model_validate(raw)
            self.results[result.key] = result

    @classmethod
    def from_file(cls, path: Path) -> "ReplayBackend":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def recorded_args(self, tool: str) -> list[dict[str, Any]]:
        return [r.args for r in self.results.values() if r.tool == tool]

    def _lookup(self, tool: str, args: dict[str, Any]) -> ToolResult:
        found = self.results.get(call_key(tool, args))
        if found is not None:
            return found
        options = self.recorded_args(tool)
        lines = [f"No recorded result for this {tool} call in replay mode."]
        if options:
            lines.append("Recorded calls for this tool include:")
            lines += [f"- {json.dumps(o, sort_keys=True)}" for o in options[:MAX_SUGGESTIONS]]
            if len(options) > MAX_SUGGESTIONS:
                lines.append(f"... and {len(options) - MAX_SUGGESTIONS} more")
        return ToolResult(
            tool=tool, args=args, summary="\n".join(lines), ok=False, data={"replay_miss": True}
        )

    def query_metrics(self, args: QueryMetricsArgs) -> ToolResult:
        return self._lookup("query_metrics", args.model_dump())

    def search_logs(self, args: SearchLogsArgs) -> ToolResult:
        return self._lookup("search_logs", args.model_dump())

    def find_slow_or_error_traces(self, args: TraceArgs) -> ToolResult:
        return self._lookup("find_slow_or_error_traces", args.model_dump())

    def get_pod_status(self, args: NamespaceArgs) -> ToolResult:
        return self._lookup("get_pod_status", args.model_dump())

    def get_k8s_events(self, args: EventsArgs) -> ToolResult:
        return self._lookup("get_k8s_events", args.model_dump())

    def get_recent_deploys(self, args: DeploysArgs) -> ToolResult:
        return self._lookup("get_recent_deploys", args.model_dump())

    def get_service_dependencies(self, args: NoArgs) -> ToolResult:
        return self._lookup("get_service_dependencies", {})
