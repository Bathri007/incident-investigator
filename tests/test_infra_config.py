"""Checks that the cluster config files agree with each other."""

import re
from pathlib import Path

import pytest
import yaml

from scripts.cluster import load_charts_config, nested_values

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = load_charts_config()


def test_every_chart_version_is_pinned() -> None:
    for release in CONFIG.releases:
        assert re.fullmatch(r"\d+\.\d+\.\d+", release.version), release.name


@pytest.mark.parametrize("release", CONFIG.releases, ids=lambda r: r.name)
def test_values_and_manifests_exist(release) -> None:
    assert (REPO_ROOT / release.values).exists()
    for manifest in release.apply_after:
        assert (REPO_ROOT / manifest).exists()


def test_every_chart_repo_is_declared() -> None:
    for release in CONFIG.releases:
        assert release.chart.split("/")[0] in CONFIG.repos


def test_secret_values_come_from_env_example() -> None:
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for release in CONFIG.releases:
        for env_name in release.secret_values.values():
            assert re.search(rf"^{env_name}=", env_example, re.MULTILINE), env_name


def test_kind_ports_match_env_example_urls() -> None:
    kind = yaml.safe_load((REPO_ROOT / "infra" / "kind" / "cluster.yaml").read_text())
    host_ports = {m["hostPort"] for m in kind["nodes"][0]["extraPortMappings"]}
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    cluster_urls = r"(?:PROMETHEUS|ALERTMANAGER|LOKI|TEMPO|GRAFANA)_URL=http://localhost:(\d+)"
    url_ports = {int(p) for p in re.findall(cluster_urls, env_example)}
    assert len(url_ports) == 5
    assert url_ports <= host_ports


def test_node_ports_are_mapped_by_kind() -> None:
    kind = yaml.safe_load((REPO_ROOT / "infra" / "kind" / "cluster.yaml").read_text())
    mapped = {m["containerPort"] for m in kind["nodes"][0]["extraPortMappings"]}
    used: set[int] = set()
    for path in (REPO_ROOT / "infra").rglob("*.yaml"):
        used |= {int(p) for p in re.findall(r"nodePort:\s*(\d+)", path.read_text())}
    assert used and used <= mapped


def test_nested_values() -> None:
    assert nested_values({"grafana.adminPassword": "x", "a": "y"}) == {
        "grafana": {"adminPassword": "x"},
        "a": "y",
    }
