"""Loki log search, with repeated lines grouped together."""

import re
import time
from collections import OrderedDict
from typing import Any

import httpx

MAX_LINE = 300
# Numbers, hex ids and UUIDs vary between otherwise identical lines.
_VARIABLE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f-]{27}\b|\b0x[0-9a-f]+\b|\b\d+(\.\d+)?\b", re.I)


def message_shape(line: str) -> str:
    return _VARIABLE.sub("#", line)[:200]


def summarize_streams(logql: str, window: str, limit: int, result: list[dict]) -> tuple[str, dict]:
    entries: list[tuple[str, str, str]] = []  # (ts_ns, service, line)
    for stream in result:
        labels = stream.get("stream", {})
        service = labels.get("service_name") or labels.get("app") or labels.get("container", "?")
        for ts, line in stream.get("values", []):
            entries.append((ts, service, line))
    entries.sort(key=lambda e: e[0], reverse=True)

    groups: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
    for ts, service, line in entries:
        key = (service, message_shape(line))
        if key not in groups:
            groups[key] = {"service": service, "line": line[:MAX_LINE], "count": 0, "latest_ns": ts}
        groups[key]["count"] += 1

    shown = list(groups.values())[:limit]
    lines = [
        f"LogQL `{logql}` over {window}: {len(entries)} lines, {len(groups)} distinct messages"
    ]
    if not entries:
        lines.append("No matching log lines.")
    for g in shown:
        repeat = f" (x{g['count']})" if g["count"] > 1 else ""
        lines.append(f"- [{g['service']}]{repeat} {g['line']}")
    return "\n".join(lines), {"line_count": len(entries), "groups": shown}


class LokiClient:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=15.0)

    def query_range(self, logql: str, seconds: int, limit: int, end: float | None = None) -> list:
        end = end or time.time()
        response = self.client.get(
            f"{self.base_url}/loki/api/v1/query_range",
            params={
                "query": logql,
                "start": int((end - seconds) * 1e9),
                "end": int(end * 1e9),
                # Fetch more than we show, so grouping sees repeats.
                "limit": min(limit * 10, 1000),
                "direction": "backward",
            },
        )
        if response.status_code != 200:
            raise RuntimeError(f"Loki HTTP {response.status_code}: {response.text[:200]}")
        return response.json()["data"]["result"]
