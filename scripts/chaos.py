"""Inject and remove fault scenarios, and watch for the alerts they cause.

Usage:
    python -m scripts.chaos inject cpu-stress      # apply fault, wait for its alert
    python -m scripts.chaos inject cpu-stress --no-wait
    python -m scripts.chaos reset cpu-stress       # remove the fault
    python -m scripts.chaos reset --all            # remove every scenario's fault
    python -m scripts.chaos alerts                 # list firing alerts
    python -m scripts.chaos list                   # list scenarios
"""

import argparse
import sys
import time

import httpx

from evals.scenario import Scenario, load_all, load_by_id
from scripts.alertmanager import FiringAlert, fetch_active_alerts, find_match
from scripts.common import require_tools, run

POLL_SECONDS = 10


def apply_fault(scenario: Scenario) -> None:
    run(["kubectl", "apply", "-f", "-"], stdin=scenario.chaos_yaml())


def remove_fault(scenario: Scenario) -> None:
    run(["kubectl", "delete", "-f", "-", "--ignore-not-found"], stdin=scenario.chaos_yaml())


def wait_for_alert(scenario: Scenario) -> FiringAlert | None:
    expected = scenario.expected_alert
    deadline = time.monotonic() + scenario.timeouts.alert_seconds
    started = time.monotonic()
    print(
        f"Waiting up to {scenario.timeouts.alert_seconds}s for {expected.alertname} "
        f"on {', '.join(expected.services)} ...",
        flush=True,
    )
    while time.monotonic() < deadline:
        try:
            match = find_match(fetch_active_alerts(), expected.alertname, expected.services)
        except httpx.HTTPError as err:
            print(f"  Alertmanager not reachable yet ({err.__class__.__name__}), retrying")
            match = None
        elapsed = int(time.monotonic() - started)
        if match:
            print(
                f"  [{elapsed:>3}s] FIRING: {match.alertname} service={match.service} "
                f"severity={match.severity} - {match.summary}"
            )
            return match
        print(f"  [{elapsed:>3}s] not firing yet", flush=True)
        time.sleep(POLL_SECONDS)
    return None


def cmd_inject(scenario_id: str, wait: bool) -> int:
    require_tools("kubectl")
    scenario = load_by_id(scenario_id)
    print(f"Injecting '{scenario.id}': {scenario.title}")
    apply_fault(scenario)
    if not wait:
        return 0
    if wait_for_alert(scenario):
        print(f"\nAlert fired. Remove the fault with: make reset SCENARIO={scenario.id}")
        return 0
    print("\nNo matching alert before the timeout. Check `make alerts` and Prometheus.")
    return 1


def cmd_reset(scenario_id: str | None, reset_all: bool) -> int:
    require_tools("kubectl")
    if not scenario_id and not reset_all:
        sys.exit("Give a scenario id, or --all.")
    scenarios = load_all() if reset_all else [load_by_id(scenario_id)]
    for scenario in scenarios:
        print(f"Removing fault '{scenario.id}' ({scenario.chaos_kind}/{scenario.chaos_name})")
        remove_fault(scenario)
    return 0


def cmd_alerts() -> int:
    try:
        alerts = fetch_active_alerts()
    except httpx.HTTPError as err:
        print(f"Could not reach Alertmanager: {err}")
        return 1
    if not alerts:
        print("No alerts firing (Watchdog is hidden).")
        return 0
    for a in alerts:
        print(f"{a.alertname:<28} service={a.service:<18} {a.severity:<9} {a.summary}")
    return 0


def cmd_list() -> int:
    for s in load_all():
        print(f"{s.id:<18} {s.ground_truth.fault_type:<18} {s.ground_truth.service:<16} {s.title}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_inject = sub.add_parser("inject")
    p_inject.add_argument("scenario")
    p_inject.add_argument("--no-wait", action="store_true")
    p_reset = sub.add_parser("reset")
    p_reset.add_argument("scenario", nargs="?")
    p_reset.add_argument("--all", action="store_true")
    sub.add_parser("alerts")
    sub.add_parser("list")
    args = parser.parse_args(argv)

    if args.command == "inject":
        return cmd_inject(args.scenario, wait=not args.no_wait)
    if args.command == "reset":
        return cmd_reset(args.scenario, args.all)
    if args.command == "alerts":
        return cmd_alerts()
    return cmd_list()


if __name__ == "__main__":
    sys.exit(main())
