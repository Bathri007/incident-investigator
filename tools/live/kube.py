"""Read-only Kubernetes queries via kubectl, summarised for the agent."""

import json
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

KubectlRunner = Callable[[list[str]], dict[str, Any]]

REVISION = "deployment.kubernetes.io/revision"


def run_kubectl(args: list[str]) -> dict[str, Any]:
    """Run a read-only kubectl command and parse its JSON output.

    With READ_KUBECONFIG set, kubectl uses the read-only service account
    (see `python -m scripts.rbac`), so investigation can never change the cluster.
    """
    kubeconfig = os.environ.get("READ_KUBECONFIG", "")
    base = ["kubectl"] + (["--kubeconfig", kubeconfig] if kubeconfig else [])
    result = subprocess.run(
        [*base, *args, "-o", "json"], capture_output=True, text=True, timeout=30
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[:300])
    return json.loads(result.stdout)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def ago(then: datetime | None, now: datetime) -> str:
    if then is None:
        return "unknown time"
    seconds = int((now - then).total_seconds())
    if seconds < 120:
        return f"{seconds}s ago"
    if seconds < 7200:
        return f"{seconds // 60}m ago"
    return f"{seconds // 3600}h ago"


def pod_service(pod: dict) -> str:
    labels = pod["metadata"].get("labels", {})
    return (
        labels.get("opentelemetry.io/name")
        or labels.get("app.kubernetes.io/component")
        or labels.get("app.kubernetes.io/name")
        or pod["metadata"]["name"]
    )


# ---------------------------------------------------------------- pods


def pod_health(pod: dict, now: datetime) -> dict[str, Any]:
    status = pod.get("status", {})
    containers = status.get("containerStatuses", [])
    restarts = sum(c.get("restartCount", 0) for c in containers)
    ready = sum(1 for c in containers if c.get("ready"))
    problems = []
    for c in containers:
        waiting = c.get("state", {}).get("waiting")
        if waiting:
            problems.append(f"{c['name']} waiting: {waiting.get('reason')}")
        last = c.get("lastState", {}).get("terminated")
        if last:
            problems.append(
                f"{c['name']} last exit: {last.get('reason')} "
                f"(code {last.get('exitCode')}, "
                f"{ago(parse_time(last.get('finishedAt')), now)})"
            )
    healthy = (
        status.get("phase") == "Running"
        and ready == len(containers)
        and not any("waiting" in p for p in problems)
    )
    return {
        "pod": pod["metadata"]["name"],
        "service": pod_service(pod),
        "phase": status.get("phase", "?"),
        "ready": f"{ready}/{len(containers)}",
        "restarts": restarts,
        "problems": problems,
        "healthy": healthy and restarts == 0,
    }


def summarize_pods(namespace: str, items: list[dict], now: datetime) -> tuple[str, dict]:
    pods = [pod_health(p, now) for p in items]
    unhealthy = [p for p in pods if not p["healthy"]]
    unhealthy.sort(key=lambda p: p["restarts"], reverse=True)
    lines = [f"Pods in {namespace}: {len(pods)} total, {len(unhealthy)} with problems or restarts"]
    for p in unhealthy[:15]:
        detail = "; ".join(p["problems"]) or "no current problem"
        lines.append(
            f"- {p['pod']} ({p['service']}): {p['phase']} ready={p['ready']} "
            f"restarts={p['restarts']} | {detail}"
        )
    healthy = sorted({p["service"] for p in pods if p["healthy"]})
    if healthy:
        lines.append(f"Healthy: {', '.join(healthy)}")
    return "\n".join(lines), {"unhealthy": unhealthy[:15], "healthy_services": healthy}


# ---------------------------------------------------------------- events


def summarize_events(
    namespace: str, window_s: int, items: list[dict], now: datetime
) -> tuple[str, dict]:
    recent = []
    for e in items:
        when = parse_time(
            e.get("lastTimestamp")
            or e.get("eventTime")
            or e.get("metadata", {}).get("creationTimestamp")
        )
        if when is None or (now - when).total_seconds() > window_s:
            continue
        obj = e.get("involvedObject", {})
        recent.append(
            {
                "type": e.get("type", "Normal"),
                "reason": e.get("reason", ""),
                "object": f"{obj.get('kind', '?')}/{obj.get('name', '?')}",
                "message": (e.get("message") or "")[:200],
                "count": e.get("count") or 1,
                "when": when,
            }
        )
    recent.sort(key=lambda e: (e["type"] != "Warning", -e["when"].timestamp()))
    lines = [
        f"Events in {namespace} (last {window_s // 60}m): {len(recent)} "
        f"({sum(e['type'] == 'Warning' for e in recent)} warnings)"
    ]
    for e in recent[:20]:
        lines.append(
            f"- {e['type']} {e['reason']} {e['object']} x{e['count']} "
            f"({ago(e['when'], now)}): {e['message']}"
        )
    data = [{**e, "when": e["when"].isoformat()} for e in recent[:20]]
    return "\n".join(lines), {"events": data}


# ---------------------------------------------------------------- deploys


def template_facts(rs: dict) -> dict[str, Any]:
    """The parts of a pod template that matter when comparing rollouts."""
    facts: dict[str, Any] = {}
    for c in rs["spec"]["template"]["spec"].get("containers", []):
        name = c["name"]
        facts[f"{name}.image"] = c.get("image", "")
        for env in c.get("env", []):
            value = env.get("value") if "value" in env else json.dumps(env.get("valueFrom"))
            facts[f"{name}.env.{env['name']}"] = value
        for kind, values in (c.get("resources") or {}).items():
            for res, amount in values.items():
                facts[f"{name}.{kind}.{res}"] = amount
        if c.get("command"):
            facts[f"{name}.command"] = " ".join(c["command"])
    return facts


def diff_facts(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    changes = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            changes.append(f"{key}: {old.get(key, '(none)')} -> {new.get(key, '(none)')}")
    return changes


def summarize_deploys(
    service: str, window_s: int, replicasets: list[dict], now: datetime
) -> tuple[str, dict]:
    by_deploy: dict[str, list[dict]] = {}
    for rs in replicasets:
        owners = rs["metadata"].get("ownerReferences", [])
        deploy = next((o["name"] for o in owners if o.get("kind") == "Deployment"), None)
        if deploy and (not service or deploy == service):
            by_deploy.setdefault(deploy, []).append(rs)

    rollouts = []
    initial: list[str] = []
    for deploy, sets in by_deploy.items():
        sets.sort(key=lambda r: int(r["metadata"].get("annotations", {}).get(REVISION, 0)))
        for i, rs in enumerate(sets):
            created = parse_time(rs["metadata"].get("creationTimestamp"))
            prev = parse_time(sets[i - 1]["metadata"].get("creationTimestamp")) if i else None
            newest = max(t for t in (created, prev) if t is not None) if created else None
            if newest is None or (now - newest).total_seconds() > window_s:
                continue
            if i == 0:
                # A first rollout has nothing to compare against (e.g. the initial install).
                initial.append(deploy)
                continue
            revision = int(rs["metadata"].get("annotations", {}).get(REVISION, 0))
            changes = diff_facts(template_facts(sets[i - 1]), template_facts(rs))
            prev_created = parse_time(sets[i - 1]["metadata"].get("creationTimestamp"))
            # `rollout undo` reuses an older ReplicaSet, so its creation time is the
            # original install time. The rollback itself happened after the previous
            # revision was created, which is the best time we know.
            rollback = prev_created is not None and created < prev_created
            when = prev_created if rollback else created
            rollouts.append(
                {
                    "deployment": deploy,
                    "revision": revision,
                    "created": when,
                    "rollback": rollback,
                    "current": rs is sets[-1],
                    "ready_replicas": rs.get("status", {}).get("readyReplicas", 0),
                    "replicas": rs.get("status", {}).get("replicas", 0),
                    "changes": changes[:8],
                }
            )
    rollouts.sort(key=lambda r: r["created"], reverse=True)
    scope = service or "all deployments"
    lines = [f"Rollouts for {scope} in the last {window_s // 60}m: {len(rollouts)}"]
    for r in rollouts[:10]:
        tag = " (current)" if r["current"] else ""
        if r["rollback"]:
            tag += " - rollback to an earlier template, done after"
        lines.append(
            f"- {r['deployment']} revision {r['revision']}{tag}, "
            f"{ago(r['created'], now)}, ready {r['ready_replicas']}/{r['replicas']}"
        )
        for change in r["changes"] or ["no template change (e.g. a restart or rollback)"]:
            lines.append(f"    {change}")
    if initial:
        lines.append(
            f"First-time rollouts (initial install, nothing to compare): "
            f"{', '.join(sorted(initial))}"
        )
    data = [{**r, "created": r["created"].isoformat()} for r in rollouts[:10]]
    return "\n".join(lines), {"rollouts": data, "initial_rollouts": sorted(initial)}


def utcnow() -> datetime:
    return datetime.now(UTC)
