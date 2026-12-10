"""Minimal Alertmanager client used by the fault-injection scripts."""

import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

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
    url = (base_url or os.environ.get("ALERTMANAGER_URL", "http://localhost:9093")).rstrip("/")
    response = httpx.get(
        f"{url}/api/v2/alerts",
        params={"active": "true", "silenced": "false", "inhibited": "false"},
        timeout=timeout,
    )
    response.raise_for_status()
    return parse_alerts(response.json())


def wait_for_alert(
    alertname: str,
    services: list[str],
    timeout_s: int,
    poll_s: int = 10,
    log=print,
) -> FiringAlert | None:
    """Poll Alertmanager until a matching alert fires, or give up after timeout_s."""
    started = time.monotonic()
    log(f"Waiting up to {timeout_s}s for {alertname} on {', '.join(services)} ...")
    while (elapsed := int(time.monotonic() - started)) < timeout_s:
        try:
            match = find_match(fetch_active_alerts(), alertname, services)
        except httpx.HTTPError as err:
            log(f"  Alertmanager not reachable ({err.__class__.__name__}), retrying")
            match = None
        if match:
            log(
                f"  [{elapsed:>3}s] FIRING: {match.alertname} service={match.service} "
                f"severity={match.severity} - {match.summary}"
            )
            return match
        log(f"  [{elapsed:>3}s] not firing yet")
        time.sleep(poll_s)
    return None


def wait_until_quiet(timeout_s: int, poll_s: int = 15, log=print) -> bool:
    """Wait until no alerts fire (except Watchdog), so the next run starts clean."""
    started = time.monotonic()
    while (elapsed := int(time.monotonic() - started)) < timeout_s:
        try:
            firing = fetch_active_alerts()
        except httpx.HTTPError:
            firing = []
        if not firing:
            return True
        names = ", ".join(sorted({f"{a.alertname}/{a.service}" for a in firing}))
        log(f"  [{elapsed:>3}s] waiting for alerts to clear: {names}")
        time.sleep(poll_s)
    return False
