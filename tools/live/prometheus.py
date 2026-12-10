"""Prometheus range queries, summarised per series."""

import time
from typing import Any

import httpx

MAX_SERIES = 10
NOISY_LABELS = {
    "__name__",
    "job",
    "instance",
    "endpoint",
    "prometheus",
    "service_instance_id",
    "metrics_path",
    "uid",
    "id",
    "image",
}


def series_label(metric: dict[str, str]) -> str:
    kept = {k: v for k, v in metric.items() if k not in NOISY_LABELS}
    if not kept:
        return "{}"
    return "{" + ", ".join(f'{k}="{v}"' for k, v in sorted(kept.items())) + "}"


def fmt(value: float) -> str:
    if value != value:  # NaN
        return "NaN"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 1:
        return f"{value:.2f}"
    return f"{value:.4f}"


def trend(values: list[float]) -> str:
    """Compare the first and last quarter of the window."""
    if len(values) < 4:
        return "flat"
    q = max(1, len(values) // 4)
    first = sum(values[:q]) / q
    last = sum(values[-q:]) / q
    base = max(abs(first), 1e-9)
    change = (last - first) / base
    if change > 0.5:
        return "rising"
    if change < -0.33:
        return "falling"
    return "flat"


def summarize_matrix(promql: str, window: str, result: list[dict[str, Any]]) -> tuple[str, dict]:
    """Summarise a Prometheus matrix result into text plus compact structured data."""
    series = []
    for item in result:
        values = [float(v) for _, v in item.get("values", []) if v not in ("NaN", "+Inf", "-Inf")]
        if not values:
            continue
        series.append(
            {
                "labels": series_label(item.get("metric", {})),
                "last": values[-1],
                "min": min(values),
                "max": max(values),
                "avg": sum(values) / len(values),
                "trend": trend(values),
            }
        )
    series.sort(key=lambda s: s["last"], reverse=True)
    shown = series[:MAX_SERIES]
    lines = [
        f"PromQL `{promql}` over {window}: {len(series)} series"
        + (f", showing top {MAX_SERIES} by last value" if len(series) > MAX_SERIES else "")
    ]
    if not series:
        lines.append("No data.")
    for s in shown:
        lines.append(
            f"- {s['labels']}: last={fmt(s['last'])} min={fmt(s['min'])} "
            f"max={fmt(s['max'])} avg={fmt(s['avg'])} trend={s['trend']}"
        )
    data = {
        "series_count": len(series),
        "series": [
            {k: (round(v, 6) if isinstance(v, float) else v) for k, v in s.items()} for s in shown
        ],
    }
    return "\n".join(lines), data


class PrometheusClient:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=15.0)

    def query_range(self, promql: str, seconds: int, end: float | None = None) -> list[dict]:
        end = end or time.time()
        step = max(15, seconds // 30)
        response = self.client.get(
            f"{self.base_url}/api/v1/query_range",
            params={"query": promql, "start": end - seconds, "end": end, "step": step},
        )
        body = response.json()
        if body.get("status") != "success":
            raise RuntimeError(body.get("error", f"HTTP {response.status_code}"))
        return body["data"]["result"]
