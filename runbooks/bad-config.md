# Runbook: bad configuration change

## Symptoms
Errors begin right after a rollout that changed environment variables, config or resource limits.
The image did not change. Logs show connection errors, missing settings or refused connections.

## How to confirm
- get_recent_deploys: look for a new revision whose changes list an env var (".env.") or limits.
- The error start time should match the rollout time.
- search_logs for the service: errors that mention the changed setting (wrong host or port).

## Fix
- rollback_deploy to the previous revision.
