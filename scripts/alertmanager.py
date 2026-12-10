"""Minimal Alertmanager client used by the fault-injection scripts."""

from dataclasses import dataclass
from typing import Any

import httpx

from scripts.common import setting

IGNORED_ALERTS = {"Watchdog", "InfoInhibitor"}


@dataclass(frozen=True)
class FiringAlert:
    alertname: str
    service: str
    severity: str
    summary: str
    starts_at: str


def parse_alerts(payload: list[dict[str, Any]]) -> list[FiringAlert]:
    """Turn Alertmanager's /api/v2/alerts JSON into simple records."""
    alerts = []
    for item in payload:
        labels = item.get("labels", {})
        name = labels.get("alertname", "")
        if name in IGNORED_ALERTS:
            continue
        if item.get("status", {}).get("state", "active") != "active":
            continue
        alerts.append(
            FiringAlert(
                alertname=name,
                service=labels.get("service", ""),
                severity=labels.get("severity", ""),
                summary=item.get("annotations", {}).get("summary", ""),
                starts_at=item.get("startsAt", ""),
            )
        )
    return alerts


def find_match(
    alerts: list[FiringAlert], alertname: str, services: list[str]
) -> FiringAlert | None:
    """Return the first alert with this name whose service is one we expect."""
    for alert in alerts:
        if alert.alertname == alertname and alert.service in services:
            return alert
    return None


def fetch_active_alerts(base_url: str | None = None, timeout: float = 5.0) -> list[FiringAlert]:
    url = (base_url or setting("ALERTMANAGER_URL", "http://localhost:9093")).rstrip("/")
    response = httpx.get(
        f"{url}/api/v2/alerts",
        params={"active": "true", "silenced": "false", "inhibited": "false"},
        timeout=timeout,
    )
    response.raise_for_status()
    return parse_alerts(response.json())
