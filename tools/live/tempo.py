"""Tempo trace search and trace summaries."""

import base64
import time
from collections import Counter
from typing import Any

import httpx

SLOW_MS = 500
MAX_TRACES = 3


def _attr(attributes: list[dict], key: str) -> str:
    for a in attributes or []:
        if a.get("key") == key:
            value = a.get("value", {})
            return str(next(iter(value.values()), "")) if value else ""
    return ""


def _span_id(raw: str) -> str:
    """Tempo returns span ids base64-encoded in trace JSON; use hex everywhere."""
    if not raw:
        return ""
    try:
        return base64.b64decode(raw).hex()
    except ValueError:
        return raw


def flatten_trace(trace_json: dict) -> list[dict[str, Any]]:
    """Turn Tempo's batches/resourceSpans JSON into a flat list of spans."""
    spans = []
    for batch in trace_json.get("batches") or trace_json.get("resourceSpans") or []:
        service = _attr(batch.get("resource", {}).get("attributes", []), "service.name")
        for scope in batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []:
            for s in scope.get("spans", []):
                start, end = int(s.get("startTimeUnixNano", 0)), int(s.get("endTimeUnixNano", 0))
                status = s.get("status") or {}
                spans.append(
                    {
                        "span_id": _span_id(s.get("spanId", "")),
                        "parent_id": _span_id(s.get("parentSpanId", "")),
                        "service": service,
                        "name": s.get("name", ""),
                        "kind": s.get("kind", ""),
                        "duration_ms": (end - start) / 1e6,
                        "error": status.get("code") == "STATUS_CODE_ERROR",
                        "status_message": (status.get("message") or "")[:200],
                    }
                )
    add_self_time(spans)
    return spans


def add_self_time(spans: list[dict]) -> None:
    """Self time = span duration minus time spent in its direct children."""
    child_total: Counter[str] = Counter()
    for s in spans:
        if s["parent_id"]:
            child_total[s["parent_id"]] += s["duration_ms"]
    for s in spans:
        s["self_ms"] = max(0.0, s["duration_ms"] - child_total.get(s["span_id"], 0.0))


def summarize_trace(trace_id: str, spans: list[dict]) -> dict[str, Any]:
    root = next((s for s in spans if not s["parent_id"]), spans[0] if spans else None)
    errors = [s for s in spans if s["error"]]
    top_self = sorted(spans, key=lambda s: s["self_ms"], reverse=True)[:3]
    return {
        "trace_id": trace_id,
        "root": f"{root['service']} {root['name']}" if root else "?",
        "duration_ms": round(root["duration_ms"], 1) if root else 0,
        "error_spans": [
            {"service": s["service"], "name": s["name"], "message": s["status_message"]}
            for s in errors[:4]
        ],
        "slowest_self_time": [
            {"service": s["service"], "name": s["name"], "self_ms": round(s["self_ms"], 1)}
            for s in top_self
        ],
    }


def dependency_edges(traces: list[list[dict]]) -> Counter[tuple[str, str]]:
    """Count caller -> callee service pairs across traces."""
    edges: Counter[tuple[str, str]] = Counter()
    for spans in traces:
        by_id = {s["span_id"]: s for s in spans}
        for s in spans:
            parent = by_id.get(s["parent_id"])
            if parent and parent["service"] and s["service"] and parent["service"] != s["service"]:
                edges[(parent["service"], s["service"])] += 1
    return edges


def format_trace_summaries(
    service: str, window: str, kind: str, found: int, summaries: list[dict]
) -> list[str]:
    lines = [f"{kind} traces involving {service} in the last {window}: {found} found"]
    for t in summaries:
        lines.append(f"- trace {t['trace_id'][:16]} root={t['root']} total={t['duration_ms']}ms")
        for e in t["error_spans"]:
            msg = f": {e['message']}" if e["message"] else ""
            lines.append(f"    ERROR in {e['service']} `{e['name']}`{msg}")
        hot = ", ".join(
            f"{s['service']} `{s['name']}` {s['self_ms']}ms" for s in t["slowest_self_time"]
        )
        lines.append(f"    most self time: {hot}")
    return lines


class TempoClient:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=20.0)

    def search(self, traceql: str, seconds: int, limit: int, end: float | None = None) -> list:
        end = int(end or time.time())
        response = self.client.get(
            f"{self.base_url}/api/search",
            params={"q": traceql, "limit": limit, "start": end - seconds, "end": end},
        )
        if response.status_code != 200:
            raise RuntimeError(f"Tempo HTTP {response.status_code}: {response.text[:200]}")
        return response.json().get("traces", [])

    def get_trace(self, trace_id: str) -> list[dict]:
        response = self.client.get(f"{self.base_url}/api/traces/{trace_id}")
        if response.status_code != 200:
            raise RuntimeError(f"Tempo HTTP {response.status_code} for trace {trace_id}")
        return flatten_trace(response.json())
