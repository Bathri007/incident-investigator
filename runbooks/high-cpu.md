# Runbook: high CPU / CPU saturation

## Symptoms
A container uses far more CPU than usual (HighCPU alert, cpu_cores near or above its limit).
Its own latency rises, and callers that depend on it get slower too. Error rate often stays low.

## How to confirm
- Compare cpu_cores for the suspect container with the other containers (cpu_cores_by_container).
- The trend should jump at the incident start, not grow slowly over days.
- Check p95 latency of the service and of its callers (get_service_dependencies).
- Rule out a recent deploy (get_recent_deploys): a new version with a hot loop is a bad_deploy.
- A process killed for memory is not a CPU problem: check memory_bytes and OOMKilled.

## Fix
- rollout_restart the deployment if a stuck worker or runaway loop is suspected.
- scale the deployment to add replicas when the load itself is the cause.
- If it started with a deploy, rollback_deploy instead.
