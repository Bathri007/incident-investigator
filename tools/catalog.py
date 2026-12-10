"""Standard tool calls: recorded for every fault run, and offered to the agent.

Replay mode can only answer calls that were recorded, so the recorder runs this
whole catalog while a fault is active. The agent is told these exact queries
exist, which keeps its replay runs and live runs comparable.
"""

from typing import Any

NAMESPACE = "otel-demo"
WINDOW = "30m"

SERVICES = [
    "ad",
    "astronomy-db",
    "cart",
    "checkout",
    "currency",
    "email",
    "flagd",
    "frontend",
    "frontend-proxy",
    "image-provider",
    "payment",
    "product-catalog",
    "quote",
    "recommendation",
    "shipping",
    "valkey-cart",
]

# Services that emit OpenTelemetry spans (databases and caches do not).
TRACED_SERVICES = [s for s in SERVICES if s not in {"astronomy-db", "valkey-cart"}]

_SERVER = 'span_kind="SPAN_KIND_SERVER"'

_NS = f'namespace="{NAMESPACE}"'
_CONTAINERS = f'{_NS}, container!="", container!="POD"'
_CALLS = "traces_span_metrics_calls_total"
_ERR = 'status_code="STATUS_CODE_ERROR"'

OVERVIEW_METRICS: dict[str, str] = {
    "cpu_cores_by_container": (
        f"sum by (container) (rate(container_cpu_usage_seconds_total{{{_CONTAINERS}}}[2m]))"
    ),
    "memory_bytes_by_container": (
        f"sum by (container) (container_memory_working_set_bytes{{{_CONTAINERS}}})"
    ),
    "restarts_10m_by_container": (
        f"sum by (container) (increase(kube_pod_container_status_restarts_total{{{_NS}}}[10m]))"
    ),
    "p95_latency_ms_by_service": (
        "histogram_quantile(0.95, sum by (le, service_name) "
        f"(rate(traces_span_metrics_duration_milliseconds_bucket{{{_SERVER}}}[5m])))"
    ),
    "error_ratio_by_service": (
        f"sum by (service_name) (rate({_CALLS}{{{_SERVER}, {_ERR}}}[5m])) / "
        f"sum by (service_name) (rate({_CALLS}{{{_SERVER}}}[5m]))"
    ),
    "requests_per_second_by_service": (f"sum by (service_name) (rate({_CALLS}{{{_SERVER}}}[5m]))"),
}

# SERVICE is replaced with the service name.
_SVC = 'service_name="SERVICE", span_kind="SPAN_KIND_SERVER"'
SERVICE_METRICS: dict[str, str] = {
    "cpu_cores": (
        'sum(rate(container_cpu_usage_seconds_total{namespace="otel-demo", '
        'container="SERVICE"}[2m]))'
    ),
    "memory_bytes": (
        'sum(container_memory_working_set_bytes{namespace="otel-demo", container="SERVICE"})'
    ),
    "p95_latency_ms": (
        "histogram_quantile(0.95, sum by (le) "
        f"(rate(traces_span_metrics_duration_milliseconds_bucket{{{_SVC}}}[5m])))"
    ),
    "error_ratio": (
        f"sum(rate({_CALLS}{{{_SVC}, {_ERR}}}[5m])) / sum(rate({_CALLS}{{{_SVC}}}[5m]))"
    ),
}

ERROR_LOG_FILTER = '|~ "(?i)(error|exception|fail|refused|timeout|panic|oom|killed)"'


def service_metric(name: str, service: str) -> str:
    return SERVICE_METRICS[name].replace("SERVICE", service)


def standard_calls() -> list[tuple[str, dict[str, Any]]]:
    """Every call the recorder makes, in order."""
    calls: list[tuple[str, dict[str, Any]]] = [
        ("get_pod_status", {"namespace": NAMESPACE}),
        ("get_k8s_events", {"namespace": NAMESPACE, "window": WINDOW}),
        ("get_recent_deploys", {"service": "", "window": "2h", "namespace": NAMESPACE}),
        ("get_service_dependencies", {}),
    ]
    calls += [("query_metrics", {"promql": q, "window": WINDOW}) for q in OVERVIEW_METRICS.values()]
    for service in SERVICES:
        for name in SERVICE_METRICS:
            calls.append(
                ("query_metrics", {"promql": service_metric(name, service), "window": WINDOW})
            )
        calls.append(
            (
                "search_logs",
                {
                    "logql": f'{{service_name="{service}"}} {ERROR_LOG_FILTER}',
                    "window": WINDOW,
                    "limit": 20,
                },
            )
        )
    for service in TRACED_SERVICES:
        calls.append(("find_slow_or_error_traces", {"service": service, "window": WINDOW}))
    return calls
