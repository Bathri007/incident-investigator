# Runbook: memory leak and OOMKilled

## Symptoms
memory_bytes grows steadily until the container hits its limit and is OOMKilled (PodOOMKilled alert).
The pod restarts, memory drops, then grows again.

## How to confirm
- get_pod_status: last termination reason OOMKilled.
- memory_bytes trend: a steady climb before each restart.
- Check whether a recent deploy lowered the memory limit (that would be bad_config).

## Fix
- rollout_restart buys time but the leak comes back.
- rollback_deploy if the leak started with a new version.
- Long term: fix the leak in code or raise the limit.
