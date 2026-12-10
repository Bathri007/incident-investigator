"""Inject and remove scenario faults on the live cluster."""

import json
import subprocess

import yaml

from evals.scenario import DEMO_NAMESPACE, ChaosFault, FlagFault, PatchFault, Scenario

FLAG_FILE = "/app/data/demo.flagd.json"
FLAG_POD = "deploy/flagd"
FLAG_CONTAINER = "flagd-ui"  # shares the flag file with flagd and has a shell


def kubectl(args: list[str], stdin: str | None = None, check: bool = True) -> str:
    print(f"$ kubectl {' '.join(args)}", flush=True)
    result = subprocess.run(
        ["kubectl", *args], input=stdin, capture_output=True, text=True, timeout=120
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"kubectl failed: {result.stderr.strip()[:300]}")
    return result.stdout


# ---------------------------------------------------------------- flags


def read_flags() -> dict:
    out = kubectl(
        ["exec", "-n", DEMO_NAMESPACE, FLAG_POD, "-c", FLAG_CONTAINER, "--", "cat", FLAG_FILE]
    )
    return json.loads(out)


def set_flag_variant(config: dict, flag: str, variant: str) -> dict:
    """Return a copy of the flagd config with one flag switched to `variant`."""
    if flag not in config.get("flags", {}):
        raise KeyError(f"unknown flag {flag!r}")
    variants = config["flags"][flag].get("variants", {})
    if variant not in variants:
        raise KeyError(f"flag {flag!r} has no variant {variant!r} (has {sorted(variants)})")
    updated = json.loads(json.dumps(config))
    updated["flags"][flag]["defaultVariant"] = variant
    return updated


def write_flags(config: dict) -> None:
    # Write in place (not rename) so flagd's file watcher sees the change.
    kubectl(
        [
            "exec",
            "-i",
            "-n",
            DEMO_NAMESPACE,
            FLAG_POD,
            "-c",
            FLAG_CONTAINER,
            "--",
            "sh",
            "-c",
            f"cat > {FLAG_FILE}",
        ],
        stdin=json.dumps(config, indent=2),
    )


def switch_flag(fault: FlagFault, variant: str) -> None:
    write_flags(set_flag_variant(read_flags(), fault.flag, variant))


# ---------------------------------------------------------------- inject / remove


def inject(scenario: Scenario) -> None:
    fault = scenario.fault
    if isinstance(fault, ChaosFault):
        kubectl(["apply", "-f", "-"], stdin=yaml.safe_dump(fault.manifest, sort_keys=False))
    elif isinstance(fault, FlagFault):
        switch_flag(fault, fault.variant)
    elif isinstance(fault, PatchFault):
        kubectl(
            [
                "patch",
                "deployment",
                fault.deployment,
                "-n",
                DEMO_NAMESPACE,
                "--type",
                "strategic",
                "-p",
                json.dumps(fault.patch),
            ]
        )


def remove(scenario: Scenario) -> None:
    fault = scenario.fault
    if isinstance(fault, ChaosFault):
        kubectl(
            ["delete", "-f", "-", "--ignore-not-found"],
            stdin=yaml.safe_dump(fault.manifest, sort_keys=False),
        )
    elif isinstance(fault, FlagFault):
        switch_flag(fault, fault.off_variant)
    elif isinstance(fault, PatchFault):
        if patch_is_active(fault):
            kubectl(["rollout", "undo", f"deployment/{fault.deployment}", "-n", DEMO_NAMESPACE])
        else:
            print(f"deployment/{fault.deployment} does not carry this patch; nothing to undo.")


def patch_is_active(fault: PatchFault) -> bool:
    """True if the live Deployment already contains every value in the patch."""
    live = json.loads(
        kubectl(["get", "deployment", fault.deployment, "-n", DEMO_NAMESPACE, "-o", "json"])
    )
    return contains(live, fault.patch)


def contains(live: object, wanted: object) -> bool:
    """Loose subset check; lists of named items are matched by their `name`."""
    if isinstance(wanted, dict):
        return isinstance(live, dict) and all(contains(live.get(k), v) for k, v in wanted.items())
    if isinstance(wanted, list):
        if not isinstance(live, list):
            return False
        for item in wanted:
            if isinstance(item, dict) and "name" in item:
                match = next(
                    (x for x in live if isinstance(x, dict) and x.get("name") == item["name"]), None
                )
                if match is None or not contains(match, item):
                    return False
            elif item not in live:
                return False
        return True
    return live == wanted
