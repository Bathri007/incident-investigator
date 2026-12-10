"""Parsing and matching of Alertmanager alerts."""

import httpx

from scripts import alertmanager
from scripts.alertmanager import fetch_active_alerts, find_match, parse_alerts


def am_alert(name: str, service: str = "", state: str = "active") -> dict:
    return {
        "labels": {"alertname": name, "service": service, "severity": "warning"},
        "annotations": {"summary": f"{name} on {service}"},
        "status": {"state": state},
        "startsAt": "2026-12-10T10:00:00Z",
    }


def test_watchdog_and_inactive_alerts_are_dropped() -> None:
    payload = [
        am_alert("Watchdog"),
        am_alert("HighCPU", "cart", state="suppressed"),
        am_alert("HighCPU", "recommendation"),
    ]
    alerts = parse_alerts(payload)
    assert [(a.alertname, a.service) for a in alerts] == [("HighCPU", "recommendation")]


def test_find_match_needs_name_and_service() -> None:
    alerts = parse_alerts([am_alert("HighCPU", "cart"), am_alert("HighLatencyP95", "frontend")])
    assert find_match(alerts, "HighCPU", ["recommendation"]) is None
    assert (
        find_match(alerts, "HighLatencyP95", ["product-catalog", "frontend"]).service == "frontend"
    )


def test_missing_labels_do_not_crash() -> None:
    alerts = parse_alerts([{"labels": {"alertname": "Odd"}}])
    assert alerts[0].service == ""


def test_fetch_active_alerts_uses_api(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/alerts"
        assert request.url.params["active"] == "true"
        return httpx.Response(200, json=[am_alert("HighCPU", "recommendation")])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(alertmanager.httpx, "get", client.get)
    alerts = fetch_active_alerts("http://am.test")
    assert alerts[0].service == "recommendation"
