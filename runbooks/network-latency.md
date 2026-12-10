# Runbook: network latency

## Symptoms
p95 latency of one service jumps (HighLatencyP95), and the services that call it slow down too.
CPU and memory look normal. Error rate may rise because of timeouts.

## How to confirm
- p95_latency_ms_by_service: find the lowest service in the call chain that is slow.
- find_slow_or_error_traces: slow spans whose self time is high point at the slow service.
- Callers show high latency but low self time: they are only waiting.
- Check cpu_cores so CPU saturation is ruled out.

## Fix
- None of the allowlisted actions fix a network problem directly. rollout_restart can move the pod to a healthy node.
- Escalate to the network or platform team if latency stays high.
