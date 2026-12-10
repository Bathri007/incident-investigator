"""Create, inspect and delete the local incident lab (kind + Helm charts).

Usage:
    python -m scripts.cluster up
    python -m scripts.cluster status
    python -m scripts.cluster down
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import yaml
from pydantic import BaseModel

from scripts.common import REPO_ROOT, require_tools, run, setting

CHARTS_FILE = REPO_ROOT / "infra" / "charts.yaml"
KIND_CONFIG = REPO_ROOT / "infra" / "kind" / "cluster.yaml"

URLS = {
    "Shop (OTel Demo)": "http://localhost:8080",
    "Grafana": "http://localhost:3300  (user: admin, password: GRAFANA_ADMIN_PASSWORD in .env)",
    "Prometheus": "http://localhost:9090",
    "Alertmanager": "http://localhost:9093",
    "Loki API": "http://localhost:3100",
    "Tempo API": "http://localhost:3200",
}


class Release(BaseModel):
    name: str
    chart: str
    version: str
    namespace: str
    values: str
    secret_values: dict[str, str] = {}
    apply_after: list[str] = []


class ChartsConfig(BaseModel):
    repos: dict[str, str]
    releases: list[Release]


def load_charts_config(path: Path = CHARTS_FILE) -> ChartsConfig:
    return ChartsConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def cluster_name() -> str:
    return setting("KIND_CLUSTER_NAME", "incident-lab")


def nested_values(flat: dict[str, str]) -> dict:
    """Turn {"a.b": "x"} into {"a": {"b": "x"}} for a Helm values file."""
    result: dict = {}
    for dotted, value in flat.items():
        node = result
        *parents, leaf = dotted.split(".")
        for key in parents:
            node = node.setdefault(key, {})
        node[leaf] = value
    return result


def resolve_secret_values(release: Release) -> dict[str, str]:
    """Look up each secret value's env var; exit if one is not set."""
    resolved = {}
    for key, env_name in release.secret_values.items():
        value = os.environ.get(env_name)
        if not value:
            sys.exit(f"{env_name} is not set. Copy .env.example to .env and fill it in.")
        resolved[key] = value
    return resolved


def cluster_exists() -> bool:
    result = run(["kind", "get", "clusters"], capture=True)
    return cluster_name() in result.stdout.split()


def create_cluster() -> None:
    if cluster_exists():
        print(f"kind cluster '{cluster_name()}' already exists, reusing it.")
        return
    run(
        [
            "kind",
            "create",
            "cluster",
            "--name",
            cluster_name(),
            "--config",
            str(KIND_CONFIG),
            "--wait",
            "180s",
        ]
    )


def add_repos(config: ChartsConfig) -> None:
    for name, url in config.repos.items():
        run(["helm", "repo", "add", name, url, "--force-update"])
    run(["helm", "repo", "update"])


def release_status(release: Release) -> str | None:
    """Return the Helm status (e.g. "deployed", "pending-install"), or None if not installed."""
    result = run(
        ["helm", "status", release.name, "-n", release.namespace, "-o", "json"],
        check=False,
        capture=True,
    )
    if result.returncode != 0:
        return None
    return json.loads(result.stdout).get("info", {}).get("status")


def clear_stuck_release(release: Release) -> None:
    """An interrupted install leaves a release "pending" and blocks upgrades; remove it."""
    if (release_status(release) or "").startswith("pending"):
        print(f"Release {release.name} is stuck from an interrupted run; removing it first.")
        run(["helm", "uninstall", release.name, "-n", release.namespace, "--wait"])


def install_release(release: Release) -> None:
    clear_stuck_release(release)
    cmd = [
        "helm",
        "upgrade",
        "--install",
        release.name,
        release.chart,
        "--version",
        release.version,
        "--namespace",
        release.namespace,
        "--create-namespace",
        "--values",
        release.values,
        "--wait",
        "--timeout",
        "20m",
    ]
    secrets = resolve_secret_values(release)
    if not secrets:
        run(cmd)
    else:
        # Write secret values to a temp file (not the command line) and delete it after.
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            yaml.safe_dump(nested_values(secrets), f)
            secret_file = f.name
        try:
            run([*cmd, "--values", secret_file])
        finally:
            os.unlink(secret_file)
    for manifest in release.apply_after:
        run(["kubectl", "apply", "-f", manifest])


def up() -> None:
    require_tools("docker", "kind", "kubectl", "helm")
    config = load_charts_config()
    create_cluster()
    run(["kubectl", "config", "use-context", f"kind-{cluster_name()}"])
    add_repos(config)
    for release in config.releases:
        print(f"\n=== Installing {release.name} ({release.chart} {release.version}) ===")
        install_release(release)
    print("\nLab is up. Open:")
    for label, url in URLS.items():
        print(f"  {label:<18} {url}")


def status() -> None:
    require_tools("docker", "kubectl")
    run(["kubectl", "get", "pods", "-A", "-o", "wide"], check=False)
    print("\nMemory used by the kind node container:")
    run(
        [
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{.Name}}  CPU {{.CPUPerc}}  MEM {{.MemUsage}}",
            f"{cluster_name()}-control-plane",
        ],
        check=False,
    )


def down() -> None:
    require_tools("kind")
    run(["kind", "delete", "cluster", "--name", cluster_name()])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=["up", "status", "down"])
    args = parser.parse_args(argv)
    {"up": up, "status": status, "down": down}[args.command]()


if __name__ == "__main__":
    main()
