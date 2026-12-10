# Runbook: pod crash loop

## Symptoms
Pods restart again and again (PodRestartingFrequently alert, CrashLoopBackOff, BackOff events).
Callers see connection refused or unavailable errors while the pod is down.

## How to confirm
- get_pod_status: restart count, last termination reason and exit code.
- get_k8s_events: Killing, BackOff, Unhealthy events for the pod.
- Exit reason OOMKilled means memory_leak_oom, not a plain crash loop.
- If the crash started right after a new image or command (get_recent_deploys), it is a bad_deploy.
- If it started after an env var change, it is a bad_config.
- Pods killed from outside (no new rollout, no OOM, exit code 137 with "Killing" events) are a pod_crash_loop.

## Fix
- rollout_restart if pods are stuck in a bad state.
- rollback_deploy if the crashes began with a new revision.
