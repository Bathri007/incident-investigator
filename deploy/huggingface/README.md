---
title: Incident Investigator
emoji: 🚨
colorFrom: red
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
---

AI on-call agent that investigates production alerts with cited evidence.
This Space runs the replay demo: telemetry was recorded from real fault
injections, and the agent's LLM calls are live.

Set these in the Space settings under "Variables and secrets":
LLM_API_KEY (secret), DEMO_ACCESS_CODE (secret), DAILY_BUDGET_USD,
RATE_LIMIT_PER_HOUR, MAX_ACTIVE_INVESTIGATIONS.
