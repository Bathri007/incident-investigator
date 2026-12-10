"""The submission ZIP must never contain secrets, dependencies or build output."""

from scripts.make_zip import denied


def test_denied_paths() -> None:
    for path in [
        ".env",
        "ui/.env.local",
        ".kube/writer.kubeconfig",
        ".venv/lib/x.py",
        "ui/node_modules/react/index.js",
        "ui/out/index.html",
        "data/incidents.db",
        "evals/results/record.log",
        "certs/server.key",
    ]:
        assert denied(path), path
    for path in [
        ".env.example",
        "ui/.env.example",
        "agent/graph.py",
        "README.md",
        "evals/fixtures/cpu-stress/20261210T120105Z.json",
    ]:
        assert not denied(path), path
