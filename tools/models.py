"""Typed inputs and outputs for the investigation tools.

Every tool takes one Pydantic args model and returns a ToolResult. A ToolResult
holds a short text summary for the LLM plus a small structured `data` dict that
the evaluation uses to check evidence. Tools never return raw dumps.
"""

import json
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

WINDOW_PATTERN = re.compile(r"^\d+[smhd]$")


def window_seconds(window: str) -> int:
    """Convert "15m" / "2h" / "30s" / "1d" to seconds."""
    if not WINDOW_PATTERN.match(window):
        raise ValueError(f"window must look like 30s, 15m, 2h or 1d, got {window!r}")
    unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[window[-1]]
    return int(window[:-1]) * unit


class _WindowArgs(BaseModel):
    window: str = Field(default="15m", description="How far back to look, e.g. 15m, 1h.")

    @field_validator("window")
    @classmethod
    def _check_window(cls, value: str) -> str:
        seconds = window_seconds(value)
        if not 30 <= seconds <= 86400:
            raise ValueError("window must be between 30s and 1d")
        return value


class QueryMetricsArgs(_WindowArgs):
    promql: str = Field(min_length=1, max_length=1000, description="A PromQL expression.")


class SearchLogsArgs(_WindowArgs):
    logql: str = Field(min_length=1, max_length=1000, description="A LogQL query.")
    limit: int = Field(default=20, ge=1, le=100)


class TraceArgs(_WindowArgs):
    service: str = Field(min_length=1, max_length=100)


class NamespaceArgs(BaseModel):
    namespace: str = Field(default="otel-demo", min_length=1, max_length=63)


class EventsArgs(_WindowArgs, NamespaceArgs):
    pass


class DeploysArgs(BaseModel):
    service: str = Field(default="", max_length=100, description="Deployment name; empty = all.")
    window: str = Field(default="2h")
    namespace: str = Field(default="otel-demo", min_length=1, max_length=63)

    @field_validator("window")
    @classmethod
    def _check_window(cls, value: str) -> str:
        window_seconds(value)
        return value


class NoArgs(BaseModel):
    pass


class ToolResult(BaseModel):
    tool: str
    args: dict[str, Any]
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    # True when the summary quotes logs or trace text written by the system under
    # investigation. That text is untrusted and must be wrapped before an LLM sees it.
    untrusted: bool = False

    @property
    def key(self) -> str:
        return call_key(self.tool, self.args)


def normalize_query(text: str) -> str:
    """Collapse whitespace so equivalent queries map to the same replay key."""
    return " ".join(text.split())


def call_key(tool: str, args: dict[str, Any]) -> str:
    """A stable key for one tool call, used to record and replay results."""
    clean = {k: normalize_query(v) if isinstance(v, str) else v for k, v in args.items()}
    return f"{tool}:{json.dumps(clean, sort_keys=True)}"
