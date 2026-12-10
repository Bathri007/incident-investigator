# Agent workflow

The agent is an explicit LangGraph state graph, not a free-form ReAct loop. Each
node does one job, and code (not the model) decides which node runs next. The
model is asked for structured answers (Pydantic schemas): hypotheses, a plan of
tool calls, or a verdict with quoted evidence.

```mermaid
flowchart TD
  S([Alert]) --> T[triage]
  T --> H[hypothesise]
  H -- "no hypothesis / budget hit" --> E[escalate]
  H --> I[investigate]
  I --> V[verify]
  V -- "confirmed with ≥2 supported claims" --> R[report]
  V -- "not yet proven, rounds left" --> I
  V -- "hypothesis rejected, next one" --> I
  V -- "all rejected, new batch allowed" --> H
  V -- "budget or batches used up" --> E
  E --> X([End: partial report, human takes over])
  R -- "investigate-only mode" --> Y([End: report])
  R --> A[check_allowlist]
  A -- "fix not allowed" --> M[save_memory]
  A --> P[propose_fix]
  P --> W{{"await_approval<br/>(graph pauses)"}}
  W -- rejected --> M
  W -- approved --> EX[execute]
  EX --> C[confirm]
  C -- "alert still firing: undo the fix" --> M
  C --> M
  M --> Z([End])
```

## Nodes

| Node | What happens |
|---|---|
| **triage** | Reads the alert, sets the severity and runs 10 fixed overview calls (pods, events, recent deploys, dependencies, error/latency/CPU/memory overviews). These become evidence `E1`, `E2` and so on. |
| **hypothesise** | Searches past incidents (memory) and runbooks with the symptoms, then asks the model for ranked hypotheses and keeps the top 3: `service` + `fault_type` + confidence + rationale. |
| **investigate** | Asks the model for up to 4 tool calls that would prove or disprove the current hypothesis, and runs them. Untrusted output (logs, traces, events) is redacted, checked for injected instructions and wrapped as data. |
| **verify** | Asks the model for a verdict: `confirmed`, `rejected` or `need_more`. A confirmation must list claims, and each claim must name an evidence id and quote text from it. Code then checks every quote against the evidence. Only claims whose quote appears in the cited result count as *supported*, and a hypothesis is confirmed only with at least 2 supported claims. |
| **report** | Builds the report: root cause, service, fault type, confidence, cited evidence, faithfulness, proposed fix, all hypotheses with their status, and the timeline. |
| **escalate** | Budget, rounds or hypothesis batches ran out without proof. Writes a partial report with the best candidates and hands the incident to a human. |
| **check_allowlist** | The proposed fix must be one of `rollout_restart`, `rollback_deploy` or `scale` (1–3 replicas), on the service the report proved. Protected services cannot be touched. |
| **propose_fix** | Computes a hash of the exact action and investigation id. |
| **await_approval** | LangGraph `interrupt`: the graph stops and its state is checkpointed. The console shows the action. Approving sends the same hash back; a changed action is refused. |
| **execute** | The write backend checks for a recorded approval with the matching hash, then runs the action with the write service account (simulated in replay mode). Every attempt goes to the audit log. |
| **confirm** | Live mode: waits until the alert clears (`CONFIRM_TIMEOUT_S`). If it does not, the fix is undone and the incident is marked `fix_failed`. |
| **save_memory** | Stores the incident (symptoms, root cause, fix, outcome) so later investigations can find it. |

## Budgets

Every investigation has hard limits (`guardrails/budget.py`, set with `BUDGET_*` env vars):

| Limit | Default |
|---|---|
| Tool calls | 40 |
| Tokens (all LLM calls) | 600,000 |
| Cost | $3.00 |
| Investigate rounds per hypothesis | 3 |
| Hypothesis batches | 2 |
| Tool calls per round | 4 |

When one runs out the agent escalates. It never guesses a confirmed root cause.

## Example timeline

```
triage        Alert HighErrorRate on checkout (critical)
triage        [E1] get_pod_status: 19 pods, 1 with problems or restarts
triage        [E3] get_recent_deploys: cart rolled out 4m ago (VALKEY_ADDR changed)
hypothesise   memory: 2 similar past incidents
hypothesise   H1 cart/bad_config 0.70 · H2 valkey-cart/dependency_down 0.20
investigate   [E11] search_logs cart errors: "Wasn't able to connect to redis"
verify        confirmed cart/bad_config (2/2 claims supported)
report        Root cause: cart bad_config. Proposed fix: rollback_deploy cart
await_approval  waiting for a human ...
execute       rollback_deploy deployment/cart (approved by on-call)
confirm       alert cleared
save_memory   saved
```
