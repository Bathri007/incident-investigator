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

import httpx

from evals import faults
from evals.alertmanager import fetch_active_alerts, wait_for_alert
from evals.scenario import load_all, load_by_id
from scripts.common import require_tools


def cmd_inject(scenario_id: str, wait: bool) -> int:
    require_tools("kubectl")
    scenario = load_by_id(scenario_id)
    print(f"Injecting '{scenario.id}': {scenario.title} ({scenario.fault.describe()})")
    faults.inject(scenario)
    if not wait:
        return 0
    expected = scenario.expected_alert
    if wait_for_alert(
        expected.alertname,
        expected.services,
        scenario.timeouts.alert_seconds,
        log=lambda m: print(m, flush=True),
    ):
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
        print(f"Removing fault '{scenario.id}' ({scenario.fault.describe()})")
        faults.remove(scenario)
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
        print(
            f"{s.id:<22} {s.fault.type:<6} {s.ground_truth.fault_type:<16} "
            f"{s.ground_truth.service:<16} {s.title}"
        )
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
