# Runbook: bad deploy (broken image or code)

## Symptoms
A new image version was rolled out, and soon after the service crashes, fails readiness, or returns errors.

## How to confirm
- get_recent_deploys: a new revision with an image change, matching the incident start.
- get_pod_status: new pods not ready, crash looping, or with a wrong command.
- Old pods of the previous revision may still be serving (rolling update stuck).

## Fix
- rollback_deploy to the previous revision.
