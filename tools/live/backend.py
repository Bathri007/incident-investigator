"""Live backend: answers tool calls from the running cluster."""

from tools.base import ToolBackend
from tools.live import kube, lab_filter
from tools.live.loki import LokiClient, summarize_streams
from tools.live.prometheus import PrometheusClient, summarize_matrix
from tools.live.tempo import (
    MAX_TRACES,
    SLOW_MS,
    TempoClient,
    dependency_edges,
    format_trace_summaries,
    summarize_trace,
)
from tools.models import (
    DeploysArgs,
    EventsArgs,
    NamespaceArgs,
    NoArgs,
    QueryMetricsArgs,
    SearchLogsArgs,
    ToolResult,
    TraceArgs,
    window_seconds,
)

DEPENDENCY_SAMPLE = 15


class LiveBackend(ToolBackend):
    def __init__(
        self,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
        kubectl: kube.KubectlRunner = kube.run_kubectl,
    ) -> None:
        self.prometheus = prometheus
        self.loki = loki
        self.tempo = tempo
        self.kubectl = kubectl

    @staticmethod
    def _check_namespace(namespace: str) -> None:
        if lab_filter.is_hidden_namespace(namespace):
            raise PermissionError(f"namespace '{namespace}' is not available to the agent")

    def query_metrics(self, args: QueryMetricsArgs) -> ToolResult:
        result = self.prometheus.query_range(args.promql, window_seconds(args.window))
        result = [
            s
            for s in result
            if not lab_filter.is_lab_stream(
                {
                    "namespace": s.get("metric", {}).get("namespace", ""),
                    "k8s_pod_name": s.get("metric", {}).get("pod", ""),
                }
            )
        ]
        summary, data = summarize_matrix(args.promql, args.window, result)
        return ToolResult(tool="query_metrics", args=args.model_dump(), summary=summary, data=data)

    def search_logs(self, args: SearchLogsArgs) -> ToolResult:
        result = self.loki.query_range(args.logql, window_seconds(args.window), args.limit)
        result = [s for s in result if not lab_filter.is_lab_stream(s.get("stream", {}))]
        summary, data = summarize_streams(args.logql, args.window, args.limit, result)
        return ToolResult(
            tool="search_logs", args=args.model_dump(), summary=summary, data=data, untrusted=True
        )

    def find_slow_or_error_traces(self, args: TraceArgs) -> ToolResult:
        seconds = window_seconds(args.window)
        svc = f'resource.service.name = "{args.service}"'
        lines: list[str] = []
        data: dict = {}
        for kind, query in (
            ("Failed", f"{{ {svc} && status = error }}"),
            ("Slow", f"{{ {svc} && duration > {SLOW_MS}ms }}"),
        ):
            found = self.tempo.search(query, seconds, limit=20)
            summaries = [
                summarize_trace(t["traceID"], self.tempo.get_trace(t["traceID"]))
                for t in found[:MAX_TRACES]
            ]
            lines += format_trace_summaries(args.service, args.window, kind, len(found), summaries)
            data[kind.lower()] = {"count": len(found), "traces": summaries}
        return ToolResult(
            tool="find_slow_or_error_traces",
            args=args.model_dump(),
            summary="\n".join(lines),
            data=data,
            untrusted=True,
        )

    def get_pod_status(self, args: NamespaceArgs) -> ToolResult:
        self._check_namespace(args.namespace)
        items = self.kubectl(["get", "pods", "-n", args.namespace])["items"]
        summary, data = kube.summarize_pods(args.namespace, items, kube.utcnow())
        return ToolResult(tool="get_pod_status", args=args.model_dump(), summary=summary, data=data)

    def get_k8s_events(self, args: EventsArgs) -> ToolResult:
        self._check_namespace(args.namespace)
        items = self.kubectl(["get", "events", "-n", args.namespace])["items"]
        items = [e for e in items if not lab_filter.is_lab_event(e)]
        summary, data = kube.summarize_events(
            args.namespace, window_seconds(args.window), items, kube.utcnow()
        )
        return ToolResult(
            tool="get_k8s_events",
            args=args.model_dump(),
            summary=summary,
            data=data,
            untrusted=True,
        )

    def get_recent_deploys(self, args: DeploysArgs) -> ToolResult:
        self._check_namespace(args.namespace)
        items = self.kubectl(["get", "replicasets", "-n", args.namespace])["items"]
        summary, data = kube.summarize_deploys(
            args.service, window_seconds(args.window), items, kube.utcnow()
        )
        return ToolResult(
            tool="get_recent_deploys", args=args.model_dump(), summary=summary, data=data
        )

    def get_service_dependencies(self, args: NoArgs) -> ToolResult:
        found = self.tempo.search("{}", 900, limit=DEPENDENCY_SAMPLE)
        traces = [self.tempo.get_trace(t["traceID"]) for t in found]
        edges = dependency_edges(traces)
        callees: dict[str, list[str]] = {}
        for (caller, callee), _ in sorted(edges.items()):
            callees.setdefault(caller, []).append(callee)
        lines = [f"Service calls seen in {len(traces)} recent traces:"]
        lines += [
            f"- {caller} -> {', '.join(targets)}" for caller, targets in sorted(callees.items())
        ]
        if not edges:
            lines.append("No cross-service calls found.")
        return ToolResult(
            tool="get_service_dependencies",
            args={},
            summary="\n".join(lines),
            data={"calls": {k: v for k, v in sorted(callees.items())}},
        )
