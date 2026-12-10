"""Hide the fault-injection machinery from the agent.

In the lab, faults come from Chaos Mesh. Its own objects, events and logs name
the fault and the target ("NetworkChaos/latency-product-catalog"), which a real
incident would never hand you. The tools drop them so evaluation scores are honest.
"""

import re

HIDDEN_NAMESPACES = {"chaos-mesh"}
_CHAOS = re.compile(r"chaos", re.IGNORECASE)


def is_hidden_namespace(namespace: str) -> bool:
    return namespace in HIDDEN_NAMESPACES


def is_lab_event(event: dict) -> bool:
    obj = event.get("involvedObject", {})
    source = event.get("source", {}).get("component", "") or event.get("reportingComponent", "")
    return bool(
        _CHAOS.search(obj.get("kind", ""))
        or obj.get("kind") == "Schedule"
        or _CHAOS.search(source)
        or _CHAOS.search(event.get("message", ""))
    )


def is_lab_stream(labels: dict[str, str]) -> bool:
    values = " ".join(
        labels.get(k, "")
        for k in ("k8s_namespace_name", "namespace", "service_name", "k8s_pod_name")
    )
    return bool(_CHAOS.search(values))
