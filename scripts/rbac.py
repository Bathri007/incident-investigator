"""Create the agent's read-only and write service accounts and their kubeconfigs.

    python -m scripts.rbac

Writes .kube/incident-reader.yaml and .kube/incident-writer.yaml (git-ignored)
with short-lived tokens, and prints the two lines to add to your .env.
"""

import json
import subprocess
import sys

from scripts.common import REPO_ROOT

RBAC_FILE = REPO_ROOT / "infra" / "k8s" / "rbac.yaml"
KUBE_DIR = REPO_ROOT / ".kube"
NAMESPACE = "incident-agent"
TOKEN_DURATION = "24h"


def kubectl(*args: str) -> str:
    return subprocess.run(["kubectl", *args], check=True, capture_output=True, text=True).stdout


def kubeconfig_for(account: str) -> str:
    config = json.loads(kubectl("config", "view", "--minify", "--raw", "-o", "json"))
    cluster = config["clusters"][0]
    token = kubectl(
        "create", "token", account, "-n", NAMESPACE, f"--duration={TOKEN_DURATION}"
    ).strip()
    return json.dumps(
        {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [{"name": "incident-lab", "cluster": cluster["cluster"]}],
            "users": [{"name": account, "user": {"token": token}}],
            "contexts": [
                {
                    "name": account,
                    "context": {
                        "cluster": "incident-lab",
                        "user": account,
                        "namespace": "otel-demo",
                    },
                }
            ],
            "current-context": account,
        },
        indent=1,
    )


def can(kubeconfig: str, verb: str, resource: str) -> bool:
    out = subprocess.run(
        ["kubectl", "--kubeconfig", kubeconfig, "auth", "can-i", verb, resource, "-n", "otel-demo"],
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() == "yes"


def main() -> int:
    kubectl("apply", "-f", str(RBAC_FILE))
    KUBE_DIR.mkdir(exist_ok=True)
    paths = {}
    for account in ("incident-reader", "incident-writer"):
        path = KUBE_DIR / f"{account}.yaml"
        path.write_text(kubeconfig_for(account), encoding="utf-8")
        paths[account] = path
    reader, writer = str(paths["incident-reader"]), str(paths["incident-writer"])
    checks = {
        "reader can list pods": can(reader, "list", "pods"),
        "reader cannot patch deployments": not can(reader, "patch", "deployments"),
        "reader cannot read secrets": not can(reader, "get", "secrets"),
        "writer can patch deployments": can(writer, "patch", "deployments"),
        "writer cannot delete deployments": not can(writer, "delete", "deployments"),
        "writer cannot read secrets": not can(writer, "get", "secrets"),
    }
    for name, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    print("\nAdd these lines to your .env:")
    print(f"READ_KUBECONFIG={reader}")
    print(f"WRITE_KUBECONFIG={writer}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
