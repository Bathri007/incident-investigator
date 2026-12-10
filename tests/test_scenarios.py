"""Every fault scenario file must be valid and consistent with the cluster setup."""

from pathlib import Path

import pytest
import yaml

from evals.scenario import SCENARIO_DIR, FaultType, Scenario, load_all, load_by_id

REPO_ROOT = Path(__file__).resolve().parent.parent
ALERT_RULES = REPO_ROOT / "infra" / "alerts" / "demo-alerts.yaml"

# Demo services that run in our cut-down OTel Demo (see infra/helm/otel-demo.yaml).
RUNNING_SERVICES = {
    "ad",
    "cart",
    "checkout",
    "currency",
    "email",
    "frontend",
    "frontend-proxy",
    "image-provider",
    "payment",
    "product-catalog",
    "quote",
    "recommendation",
    "shipping",
    "flagd",
    "valkey-cart",
    "astronomy-db",
}

SCENARIOS = load_all()


def defined_alert_names() -> set[str]:
    rule_file = yaml.safe_load(ALERT_RULES.read_text(encoding="utf-8"))
    return {
        rule["alert"]
        for group in rule_file["spec"]["groups"]
        for rule in group["rules"]
        if "alert" in rule
    }


def test_at_least_three_scenarios() -> None:
    assert len(SCENARIOS) >= 3


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
def test_id_matches_file_name(scenario: Scenario) -> None:
    assert (SCENARIO_DIR / f"{scenario.id}.yaml").exists()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
def test_ground_truth_service_is_running(scenario: Scenario) -> None:
    assert scenario.ground_truth.service in RUNNING_SERVICES


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
def test_expected_alert_is_defined(scenario: Scenario) -> None:
    assert scenario.expected_alert.alertname in defined_alert_names()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
def test_chaos_targets_ground_truth_service(scenario: Scenario) -> None:
    spec = scenario.chaos["spec"]
    # A Schedule wraps the real chaos spec one level down (e.g. spec.podChaos).
    if scenario.chaos_kind == "Schedule":
        spec = next(v for k, v in spec.items() if k.endswith("Chaos"))
    labels = spec["selector"]["labelSelectors"]
    assert labels["opentelemetry.io/name"] == scenario.ground_truth.service


def test_chaos_names_are_unique() -> None:
    names = [s.chaos_name for s in SCENARIOS]
    assert len(names) == len(set(names))


def test_unknown_scenario_lists_known_ones() -> None:
    with pytest.raises(FileNotFoundError, match="cpu-stress"):
        load_by_id("does-not-exist")


def test_bad_chaos_namespace_is_rejected() -> None:
    data = yaml.safe_load((SCENARIO_DIR / "cpu-stress.yaml").read_text(encoding="utf-8"))
    data["chaos"]["metadata"]["namespace"] = "kube-system"
    with pytest.raises(ValueError, match="namespace"):
        Scenario.model_validate(data)


def test_bad_fault_type_is_rejected() -> None:
    data = yaml.safe_load((SCENARIO_DIR / "cpu-stress.yaml").read_text(encoding="utf-8"))
    data["ground_truth"]["fault_type"] = "gremlins"
    with pytest.raises(ValueError):
        Scenario.model_validate(data)


def test_initial_fault_types_cover_m0_set() -> None:
    covered = {s.ground_truth.fault_type for s in SCENARIOS}
    assert {
        FaultType.CPU_SATURATION,
        FaultType.POD_CRASH_LOOP,
        FaultType.NETWORK_LATENCY,
    } <= covered
