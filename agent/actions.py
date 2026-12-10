"""Investigation actions the LLM can choose, and how each becomes a tool call.

Most actions name a standard query from tools/catalog.py (for example
"error_ratio of cart"), so the same action works in live and replay mode. Free
PromQL/LogQL is allowed too, but replay mode can only answer recorded queries.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from tools.catalog import (
    ERROR_LOG_FILTER,
    NAMESPACE,
    OVERVIEW_METRICS,
    SERVICE_METRICS,
    WINDOW,
    service_metric,
)

ActionKind = Literal[
    "service_metric",
    "overview_metric",
    "error_logs",
    "traces",
    "pods",
    "events",
    "deploys",
    "dependencies",
    "promql",
    "logql",
    "runbooks",
    "past_incidents",
]


class Action(BaseModel):
    kind: ActionKind
    service: str = Field(default="", description="Service name, for per-service actions.")
    metric: str = Field(
        default="",
        description=f"service_metric: one of {sorted(SERVICE_METRICS)}; "
        f"overview_metric: one of {sorted(OVERVIEW_METRICS)}",
    )
    query: str = Field(default="", description="PromQL, LogQL, or search text.")
    why: str = Field(default="", description="What this call should prove or rule out.")


class ActionPlan(BaseModel):
    actions: list[Action] = Field(description="1 to 4 actions, most useful first.")


ACTION_HELP = f"""Available actions (kind: what it does):
- service_metric: per-service metric over the last {WINDOW}. metric is one of {sorted(SERVICE_METRICS)}.
- overview_metric: one metric for all services. metric is one of {sorted(OVERVIEW_METRICS)}.
- error_logs: error-looking log lines for one service.
- traces: slow or failed traces for one service, with the slowest or failing spans.
- pods: pod status (readiness, restarts, last termination reason).
- events: Kubernetes events (warnings first).
- deploys: rollouts in the last 2h and what changed in each.
- dependencies: which service calls which.
- promql / logql: a custom query in `query` (live mode only; replay mode may not have it).
- runbooks: search the team runbooks with `query`.
- past_incidents: search similar past incidents with `query` (symptoms)."""  # noqa: E501


def to_tool_call(action: Action) -> tuple[str, dict[str, Any]] | None:
    """Map an action to (tool, args). Returns None when the action is malformed."""
    k, svc = action.kind, action.service.strip()
    if k == "service_metric":
        if not svc or action.metric not in SERVICE_METRICS:
            return None
        return "query_metrics", {"promql": service_metric(action.metric, svc), "window": WINDOW}
    if k == "overview_metric":
        if action.metric not in OVERVIEW_METRICS:
            return None
        return "query_metrics", {"promql": OVERVIEW_METRICS[action.metric], "window": WINDOW}
    if k == "error_logs":
        if not svc:
            return None
        logql = f'{{service_name="{svc}"}} {ERROR_LOG_FILTER}'
        return "search_logs", {"logql": logql, "window": WINDOW, "limit": 20}
    if k == "traces":
        return ("find_slow_or_error_traces", {"service": svc, "window": WINDOW}) if svc else None
    if k == "pods":
        return "get_pod_status", {"namespace": NAMESPACE}
    if k == "events":
        return "get_k8s_events", {"namespace": NAMESPACE, "window": WINDOW}
    if k == "deploys":
        return "get_recent_deploys", {"service": "", "window": "2h", "namespace": NAMESPACE}
    if k == "dependencies":
        return "get_service_dependencies", {}
    if k == "promql":
        return (
            ("query_metrics", {"promql": action.query, "window": WINDOW}) if action.query else None
        )
    if k == "logql":
        if not action.query:
            return None
        return "search_logs", {"logql": action.query, "window": WINDOW, "limit": 20}
    if k == "runbooks":
        return ("search_runbooks", {"query": action.query or svc}) if action.query or svc else None
    if k == "past_incidents":
        return ("search_past_incidents", {"symptoms": action.query}) if action.query else None
    return None


TRIAGE_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("get_pod_status", {"namespace": NAMESPACE}),
    ("get_k8s_events", {"namespace": NAMESPACE, "window": WINDOW}),
    ("get_recent_deploys", {"service": "", "window": "2h", "namespace": NAMESPACE}),
    ("get_service_dependencies", {}),
] + [("query_metrics", {"promql": q, "window": WINDOW}) for q in OVERVIEW_METRICS.values()]
