# Runbook: dependency down (database, cache, queue)

## Symptoms
A backing service such as a database (astronomy-db) or cache (valkey-cart) is unavailable.
The services that use it return errors; the dependency itself emits no traces.
The alert usually fires on the callers, not on the dependency.

## How to confirm
- get_pod_status: the dependency pod is not ready or keeps failing.
- search_logs of the callers: "connection refused", "no such host", timeouts to the dependency.
- get_service_dependencies: map which callers use it. All callers of the same dependency fail at once.
- The root cause is the dependency itself, not the callers that alert.

## Fix
- rollout_restart the dependency if its pod is stuck.
- Escalate if data loss is possible.
