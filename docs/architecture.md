# Architecture

## Problem

When a production alert fires, an on-call engineer has to work out *which* service
is broken and *why*, often at 3 a.m., by jumping between dashboards, logs, traces
and `kubectl`. The alert usually names a symptom (checkout errors), not the cause
(a bad config change on cart). This project builds an agent that does that first
investigation and backs every claim with a tool result. It then proposes a safe
fix and waits for a human to approve it.

## System overview

```mermaid
flowchart LR
  subgraph Cluster["kind cluster (live mode)"]
    Demo["OpenTelemetry Demo<br/>13 services"]
    Chaos["Chaos Mesh<br/>fault injection"]
    Obs["Prometheus · Loki · Tempo<br/>Alertmanager"]
    Chaos --> Demo --> Obs
  end

  Fixtures[("Recorded fixtures<br/>evals/fixtures")]

  subgraph App["Application (Docker Compose)"]
    API["FastAPI<br/>api/"]
    Q[("Redis<br/>job queue")]
    W["Worker<br/>LangGraph agent"]
    PG[("Postgres + pgvector<br/>investigations · checkpoints · memory")]
    API --> Q --> W
    W --> PG
    API --> PG
  end

  UI["Next.js console<br/>ui/"] -- "REST + SSE timeline<br/>approve / reject" --> API
  Obs -- "webhook" --> API
  W -- "read tools (read-only SA)" --> Obs
  W -. "replay mode" .-> Fixtures
  W -- "approved fixes only<br/>(write SA)" --> Demo
  W -- "structured output" --> LLM["Gemini or Claude API<br/>or Ollama"]
  W -. "traces" .-> LF["Langfuse"]
```

## Components

| Folder | What it does | Main frameworks |
|---|---|---|
| `agent/` | The LangGraph state graph, its nodes, prompts, the LLM wrapper and the report builder | LangGraph, Pydantic, Google Gen AI SDK, Anthropic SDK |
| `tools/` | One `ToolBackend` interface with two implementations: `live/` (Prometheus, Loki, Tempo, kubectl) and `replay/` (fixtures). Each tool returns a short summary, never a raw dump | httpx, kubectl |
| `memory/` | Past-incident store (pgvector, or JSON without Postgres) and BM25 runbook search over `runbooks/` | psycopg, pgvector |
| `guardrails/` | Redaction, untrusted-text wrapping, injection detection, fix allowlist, approval gate, budgets | - |
| `api/` | Investigations, server-sent-event timeline, approvals, Alertmanager webhook, demo protections | FastAPI |
| `worker/` | Runs jobs from the queue; pauses and resumes graphs through the checkpointer | Redis, LangGraph checkpointers |
| `ui/` | Incident console: start, live timeline, cited report, evidence, approve/reject | Next.js (static export), TypeScript |
| `evals/` | 30 fault scenarios, fixture recorder, scoring harness, injection test, report generator | pytest, Chaos Mesh |
| `infra/` | kind config, Helm values, alert rules, RBAC service accounts | Helm, kube-prometheus-stack |

## Two data modes

The agent code is the same in both modes. Only the tool backend changes.

- **live**: tools query the real cluster. This is used for recording fixtures, for live evals (`make eval-live`) and for real remediation.
- **replay**: tools answer from a fixture recorded while a real fault was active.
  Each fixture holds the results of 104 standard tool calls: every service × every
  metric, log, trace and Kubernetes view. When the agent asks for something that was
  not recorded, the replay backend says so and lists the closest recorded calls.
  The LLM calls are still live. Replay runs the public demo and CI.

## Models

`LLM_PROVIDER` picks the backend:

- `gemini`: Gemini through Google's Gen AI SDK, with JSON-schema structured output
  (the Pydantic schema is passed as `response_json_schema`; an answer that does not
  validate is retried once with the error). The default model is `gemini-4-hydrogen` (on the free tier)
  with thinking level `high` (`LLM_EFFORT`). Compare models with `agent@<model>`.
- `anthropic`: Claude through the Anthropic SDK, with structured outputs
  (`messages.parse` with Pydantic models). The default model is `claude-opus-5-5`
  at effort `high`. Any Claude model can be set with `LLM_MODEL`, and evals compare
  models with `agent@<model>`.
- `ollama`: a local open model with a JSON schema format, used for the open-model baseline.

Every call records tokens, latency and cost (USD and INR), so budgets and reports use real numbers.

## Storage

| Data | Postgres (Compose / production) | Without Postgres |
|---|---|---|
| Investigations, events, approvals, write audit | `api/store.py` tables | SQLite `data/incidents.db` |
| Graph checkpoints (a paused investigation waiting for approval) | `langgraph-checkpoint-postgres` | SQLite `data/checkpoints.db` |
| Past incidents | pgvector table, cosine search | JSON file |

Checkpoints only rebuild an allowlisted set of state types (`worker/jobs.py`, `STATE_TYPES`).

See [workflow.md](workflow.md) for the agent loop, [safety.md](safety.md) for the
safety model and [evaluation.md](evaluation.md) for how it is measured.
