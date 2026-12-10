# Runbook: general alert triage

## First five minutes
- Read the alert: which service, which symptom (errors, latency, CPU, restarts, memory).
- get_pod_status and get_k8s_events: anything unhealthy right now?
- get_recent_deploys: did anything change in the last two hours?
- get_service_dependencies: who calls the alerting service, and who does it call?

## Find the source, not the symptom
- Symptoms spread upwards: when a backend fails, the frontend and frontend-proxy alert too.
- Follow the call chain down to the deepest service that shows the problem.
- A dependency with no traces (database, cache) can still be the root cause.
