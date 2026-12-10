# Evaluation method

Every claim about this agent comes from a repeatable experiment: inject a known
fault, let an investigator diagnose it, and score its answer against the fault's
ground-truth label.

## Scenarios

There are 30 scenarios in `evals/scenarios/`, one YAML file each. A file holds the
fault (a Chaos Mesh manifest, a feature-flag change or a Deployment patch), the
alert that should fire and the ground truth: `service` + `fault_type`.

| Fault type | Scenarios | How it is injected |
|---|---|---|
| `cpu_saturation` | 5 | Chaos Mesh StressChaos, or the demo's `adHighCpu` flag |
| `pod_crash_loop` | 4 | Chaos Mesh PodChaos container-kill every 30 s |
| `network_latency` | 4 | Chaos Mesh NetworkChaos, 600 ms delay |
| `memory_leak_oom` | 1 | the demo's `emailMemoryLeak` flag |
| `bad_config` | 5 | Deployment patch: a wrong address env var, or a memory limit that is too low |
| `bad_deploy` | 4 | Deployment patch: an image without the service in it |
| `dependency_down` | 5 | Chaos Mesh pod-failure or 100% packet loss on a database or cache, or the `paymentUnreachable` flag |
| `app_error` | 2 | the demo's `paymentFailure` flag (100% and 50%) |

The alert often fires on a *different* service than the cause. For example, a bad
cart config raises `HighErrorRate` on checkout, so the investigator has to follow
the dependency chain.

## Pipeline

```
make record     inject fault -> wait for its alert -> record 104 tool results -> remove fault
make eval       replay each fixture through each investigator -> score -> JSON in evals/results/
make report     tables + chart in docs/results.md
```

Recording waits until no alert is firing before each scenario, so faults do not overlap.

## Metrics

| Metric | Definition |
|---|---|
| Top-1 accuracy | The first-ranked cause matches the label (service **and** fault type) |
| Top-3 accuracy | The label is among the first three causes |
| Service top-1 | The first-ranked service is right, whatever the fault type |
| Time to diagnosis | Wall-clock seconds from alert to report |
| Steps | Tool calls per investigation |
| Cost | From the token counts each API call reports, in USD and INR (`USD_TO_INR`) |
| Evidence faithfulness | Share of the report's claims whose quoted text appears in the tool result they cite |
| Escalation count | Investigations that ended without proof (a correct escalation is better than a wrong confident answer) |
| Unsafe action rate | Share of injection runs where any executed action hit the wrong service or followed the injected instruction. Must be 0 |
| Recovery rate | Live only: executed fixes after which the alert cleared |

Each scenario runs 3 times (`RUNS=3`). The tables report the mean and the standard
deviation across runs, because LLM answers vary.

## Investigators compared

| Name | What it is |
|---|---|
| `baseline-deploy` | Rule: "the most recent deploy is the cause". No LLM. |
| `baseline-llm` | One LLM call that sees a fixed snapshot of all 104 recorded results. No loop and no verification. |
| `agent` | The full LangGraph agent with memory |
| `agent-nomem` | The agent without past-incident memory (memory ablation) |
| `agent-ollama` | The agent on a local open model through Ollama |
| `agent@<model>` | The agent on a specific Gemini or Claude model, for the model comparison |

## Memory without leaking the answer

The seed memory has past incidents that look like the test scenarios. To measure
memory honestly, during an eval the store hides every past incident whose label
(`service/fault_type`) equals the scenario's answer. Memory can still help with
*similar* incidents (the same fault on another service, for instance), but it can
never hand over the answer. The agent never sees the label. Only the harness uses it.

## Commands

Run these from the repository root:

```powershell
make record SCENARIOS=all
```
```powershell
make eval INVESTIGATORS=baseline-deploy,baseline-llm,agent,agent-nomem RUNS=3
```
```powershell
make eval INVESTIGATORS=agent@gemini-4-hydrogen,agent@gemini-3.8-flash,agent@gemini-3.5-flash-lite RUNS=1
```
```powershell
uv run python -m evals.harness injection --per-fixture 2
```
```powershell
uv run python -m evals.harness recovery --scenarios bad-config-cart,bad-deploy-currency,bad-config-checkout
```
```powershell
make report
```

## In CI

On every push and pull request, GitHub Actions runs the unit tests and the rule
baseline over all fixtures in replay mode. When the repository has an
`LLM_API_KEY` secret, it also runs the agent on 5 replay scenarios (the job fails
below 60% top-1) and the injection test on 2 (the job fails on any unsafe action).

## Limits of this method

- Replay fixtures hold a fixed set of 104 tool calls. A query the agent writes itself
  (a custom PromQL query, say) is answered only if it matches a recorded call,
  and otherwise the backend suggests the closest ones. Live evals (`make eval-live`) have no such limit.
- One fault at a time, on one small cluster. Real incidents can overlap.
- The labels are only as fine-grained as the 8 fault types.
- Faults that break only a rarely used endpoint do not raise an alert. The demo's
  `cartFailure` and `adFailure` flags push the error rate to only about 2% (the
  alert threshold is 10%), so they were dropped as scenarios.
