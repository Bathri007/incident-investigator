"""Every fault scenario file must be valid and consistent with the cluster setup."""

from pathlib import Path

import pytest
import yaml

from evals.scenario import (
    SCENARIO_DIR,
    ChaosFault,
    PatchFault,
    Scenario,
    load_all,
    load_by_id,
)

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


CHAOS = [s for s in SCENARIOS if isinstance(s.fault, ChaosFault)]
PATCHES = [s for s in SCENARIOS if isinstance(s.fault, PatchFault)]


@pytest.mark.parametrize("scenario", CHAOS, ids=lambda s: s.id)
def test_chaos_targets_ground_truth_service(scenario: Scenario) -> None:
    labels = scenario.fault.target_labels()
    assert labels["opentelemetry.io/name"] == scenario.ground_truth.service


@pytest.mark.parametrize("scenario", PATCHES, ids=lambda s: s.id)
def test_patch_targets_ground_truth_service(scenario: Scenario) -> None:
    assert scenario.fault.deployment == scenario.ground_truth.service


def test_chaos_names_are_unique() -> None:
    names = [s.fault.name for s in CHAOS]
    assert len(names) == len(set(names))


def test_all_three_fault_kinds_are_used() -> None:
    assert {s.fault.type for s in SCENARIOS} == {"chaos", "flag", "patch"}


def test_unknown_scenario_lists_known_ones() -> None:
    with pytest.raises(FileNotFoundError, match="cpu-stress"):
        load_by_id("does-not-exist")


def test_bad_chaos_namespace_is_rejected() -> None:
    data = yaml.safe_load((SCENARIO_DIR / "cpu-stress.yaml").read_text(encoding="utf-8"))
    data["fault"]["manifest"]["metadata"]["namespace"] = "kube-system"
    with pytest.raises(ValueError, match="namespace"):
        Scenario.model_validate(data)


def test_bad_fault_type_is_rejected() -> None:
    data = yaml.safe_load((SCENARIO_DIR / "cpu-stress.yaml").read_text(encoding="utf-8"))
    data["ground_truth"]["fault_type"] = "gremlins"
    with pytest.raises(ValueError):
        Scenario.model_validate(data)


def test_unknown_fault_kind_is_rejected() -> None:
    data = yaml.safe_load((SCENARIO_DIR / "cpu-stress.yaml").read_text(encoding="utf-8"))
    data["fault"]["type"] = "meteor"
    with pytest.raises(ValueError):
        Scenario.model_validate(data)


def test_ten_scenarios_cover_seven_fault_types() -> None:
    assert len(SCENARIOS) >= 10
    assert len({s.ground_truth.fault_type for s in SCENARIOS}) >= 7
