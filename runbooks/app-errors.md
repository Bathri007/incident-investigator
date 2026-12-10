# Runbook: application errors (bug or failing feature)

## Symptoms
One service returns errors (HighErrorRate) while its pods are healthy, CPU and memory are normal,
and there was no recent deploy. Often a feature flag, bad input or a bug in one code path.

## How to confirm
- error_ratio_by_service: find the deepest service in the call chain with errors.
- find_slow_or_error_traces: error spans and their messages show where the error is raised.
- search_logs for the service: exceptions with the same message, repeated.
- Callers show errors too, but their error spans point to the failing service.

## Fix
- None of the allowlisted actions fix a code bug. Escalate to the owning team.
- rollout_restart only if the service holds bad in-memory state.
