# Incident Investigator

An AI agent that acts like an on-call engineer for a microservice system. When an
alert fires, it triages the alert, forms hypotheses, gathers evidence from metrics,
logs, traces and Kubernetes, writes a root-cause report with cited evidence, and
proposes a safe fix that a human must approve.

> Status: **M0 – lab environment.** The agent itself is built in later milestones
> (see [PROJECT_BRIEF.md](PROJECT_BRIEF.md) section 8).

## Team

| Name | Roll number | Contribution |
|---|---|---|
| _Name 1_ | _Roll no._ | _To be filled_ |
| _Name 2_ | _Roll no._ | _To be filled_ |

## What is in the lab (M0)

- **kind** single-node Kubernetes cluster
- **OpenTelemetry Demo** (cut down to 13 services to fit 16 GB of RAM)
- **Prometheus + Alertmanager** (kube-prometheus-stack), **Loki** (logs), **Tempo** (traces), **Grafana**
- **Chaos Mesh** for fault injection, with scripted scenarios in [evals/scenarios](evals/scenarios)
- Alert rules in [infra/alerts/demo-alerts.yaml](infra/alerts/demo-alerts.yaml)

| Scenario | Fault | Ground-truth service | Expected alert |
|---|---|---|---|
| `cpu-stress` | CPU saturation | recommendation | HighCPU |
| `pod-crashloop` | Container killed every 30 s | cart | PodRestartingFrequently |
| `network-latency` | 600 ms network delay | product-catalog | HighLatencyP95 |

## Quick start

Full setup steps, including installing Docker, are in [RUN_LOCALLY.md](RUN_LOCALLY.md).

```powershell
make setup
make up
make inject SCENARIO=cpu-stress
make reset SCENARIO=cpu-stress
make down
```

## Repository layout

```
agent/       LangGraph graph (M2)
tools/       tool interface + live/ and replay/ backends (M1)
memory/      past-incident store and runbook search (M3)
api/         FastAPI service (M5)
worker/      investigation queue consumer (M5)
guardrails/  allowlist, approvals, budgets, redaction (M4)
evals/       scenarios, fixtures, harness, results
infra/       kind config, Helm values, alert rules
scripts/     Makefile helpers (cluster setup, fault injection)
runbooks/    markdown runbooks (M3)
ui/          Next.js incident console (M5)
tests/       pytest suite
docs/        architecture and method docs
```

## Security

No credentials are stored in this repo. Settings come from `.env` (copied from
`.env.example`, never committed). A gitleaks pre-commit hook blocks commits that contain secrets.
