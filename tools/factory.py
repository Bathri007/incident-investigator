"""Pick the tool backend for the current DATA_SOURCE."""

import os
from pathlib import Path

from tools.base import ToolBackend


def live_backend() -> ToolBackend:
    from tools.live.backend import LiveBackend
    from tools.live.loki import LokiClient
    from tools.live.prometheus import PrometheusClient
    from tools.live.tempo import TempoClient

    return LiveBackend(
        prometheus=PrometheusClient(os.environ.get("PROMETHEUS_URL", "http://localhost:9090")),
        loki=LokiClient(os.environ.get("LOKI_URL", "http://localhost:3100")),
        tempo=TempoClient(os.environ.get("TEMPO_URL", "http://localhost:3200")),
    )


def replay_backend(fixture_path: Path) -> ToolBackend:
    from tools.replay.backend import ReplayBackend

    return ReplayBackend.from_file(fixture_path)


def get_backend(fixture_path: Path | None = None) -> ToolBackend:
    """DATA_SOURCE=live (default) or replay. Replay needs a fixture file."""
    source = os.environ.get("DATA_SOURCE", "live")
    if source == "live":
        return live_backend()
    if source == "replay":
        if fixture_path is None:
            raise ValueError("DATA_SOURCE=replay needs a fixture file")
        return replay_backend(fixture_path)
    raise ValueError(f"DATA_SOURCE must be 'live' or 'replay', got {source!r}")
