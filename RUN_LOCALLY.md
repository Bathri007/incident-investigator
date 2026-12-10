# Run it locally

There are two ways to run the project:

- **Replay demo only** (sections 1, 2 and 6): Docker plus a Gemini or Claude API key. No
  cluster is needed; the agent investigates recorded incidents.
- **Full lab** (all sections): a kind cluster with the OpenTelemetry Demo, live fault
  injection, live investigations and real (approved) fixes.

Every command below runs in PowerShell **from the repository folder**, for example:

```powershell
Set-Location D:\projects\incident-investigator
```

Tested on Windows 11 with 16 GB RAM. Linux and macOS work the same way after
step 1 (install Docker, kind, kubectl, helm, uv, make and gitleaks with your
package manager).

## Requirements

| | Minimum |
|---|---|
| RAM | 16 GB (the lab uses about 6 GB) |
| Free disk | 30 GB for Docker images |
| CPU | 4 cores, 8 recommended |

## 1. One-time install (Windows)

Steps marked **(admin)** must run in PowerShell opened with **Run as administrator**.

1. **(admin)** Install WSL2, then restart the computer:

   ```powershell
   wsl --install --no-distribution
   ```

2. Limit how much RAM Docker's VM may use. Create `C:\Users\<you>\.wslconfig` with:

   ```ini
   [wsl2]
   memory=8GB
   processors=8
   swap=8GB
   swapfile=D:\\wsl\\swap.vhdx
   ```

3. **(admin)** Install Docker Desktop:

   ```powershell
   winget install -e --id Docker.DockerDesktop
   ```

   Start Docker Desktop. In **Settings → Resources → Advanced → Disk image location**,
   choose a drive with 30 GB free (for example `D:\DockerData`), then **Apply & restart**.

4. **(admin)** Install GNU make:

   ```powershell
   choco install make -y
   ```

5. Command-line tools (no admin needed):

   ```powershell
   winget install -e --id Kubernetes.kind --scope user
   winget install -e --id Kubernetes.kubectl --scope user
   winget install -e --id Helm.Helm --scope user
   winget install -e --id astral-sh.uv --scope user
   winget install -e --id Gitleaks.Gitleaks --scope user
   uv tool install pre-commit
   ```

Open a new PowerShell window afterwards so the new tools are on your PATH.

## 2. Project setup

From the repo folder (for example `D:\projects\incident-investigator`):

```powershell
Copy-Item .env.example .env
```

Edit `.env` (it is git-ignored, never commit it):

- `GRAFANA_ADMIN_PASSWORD`: a password of your choice (full lab only).
- `LLM_PROVIDER`: `gemini` for Gemini, `anthropic` for Claude.
- `LLM_API_KEY`: the API key for that provider.
  - Gemini: create one at https://aistudio.google.com/apikey.
  - Claude: create one at https://platform.claude.com (API keys page). On your own
    machine you can instead leave it empty and run `ant auth login`.
- Optional: `LLM_MODEL`. Empty means `gemini-4-hydrogen` (Gemini) or `claude-opus-5-5`
  (Claude). On a free Gemini key use `gemini-4-hydrogen`, `gemini-3.8-flash` or
  `gemini-3.5-flash-lite`; `gemini-4-carbon` needs billing turned on.
- Optional: Langfuse keys for tracing.

Then install the Python packages and the pre-commit hooks:

```powershell
make setup
```

Install the console's packages (needs Node.js 20 or newer, `winget install -e --id OpenJS.NodeJS.LTS --scope user`):

```powershell
npm --prefix ui ci
```

## 3. Start the lab

```powershell
make up
```

The first run downloads about 6–8 GB of images and takes 10–20 minutes.
When it finishes it prints these addresses:

| What | URL |
|---|---|
| Demo shop | http://localhost:8080 |
| Grafana | http://localhost:3300 |
| Prometheus | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |

Check health and memory use with `make status`.

## 4. Inject a fault

```powershell
make scenarios
make inject SCENARIO=cpu-stress
```

The command applies the fault, then polls Alertmanager every 10 seconds until the
expected alert fires (usually 2–3 minutes). Remove the fault afterwards:

```powershell
make reset SCENARIO=cpu-stress
```

## 5. Stop

```powershell
make down
```

This deletes the cluster and frees its memory. `make up` recreates it.

## 6. Run the incident console

### With Docker (Postgres, Redis, API, worker)

```powershell
make demo
```

This builds the image, starts the stack and opens http://localhost:8000. The first
build takes a few minutes. `make demo` also writes a random `POSTGRES_PASSWORD`
into `.env` the first time. Stop it with:

```powershell
make demo-down
```

### Without Docker (SQLite, jobs inside the API)

Build the console once:

```powershell
npm --prefix ui run build
```

Then start the API, which also serves the console:

```powershell
uv run uvicorn api.main:get_app --factory --port 8000
```

Open http://localhost:8000, pick an incident and press **Start investigation**.
The timeline updates live. When the agent proposes a fix, type your name and press
**Approve** or **Reject**. In replay mode the fix is simulated.

### Live mode (full lab)

1. Create the agent's service accounts. This writes kubeconfigs with short-lived
   tokens into `.kube\` (git-ignored) and prints two lines (`READ_KUBECONFIG=...`,
   `WRITE_KUBECONFIG=...`) to copy into `.env`. Run it again when the tokens expire:

   ```powershell
   uv run python -m scripts.rbac
   ```

2. In `.env` set `DATA_SOURCE=live`, then start the API without Docker as shown above
   (it needs `kubectl` and the cluster ports on localhost).
3. Inject a fault in a second PowerShell window:

   ```powershell
   make inject SCENARIO=bad-config-cart
   ```

4. The alert appears under **Firing alerts** in the console. Press **Investigate**.
   An approved fix runs for real, and the agent then waits for the alert to clear.
5. Clean up afterwards:

   ```powershell
   make reset SCENARIO=bad-config-cart
   ```

## 7. Run the evaluations

Record fixtures from the live cluster (about 8 minutes per scenario; skip this to use
the fixtures already in `evals/fixtures`):

```powershell
make record SCENARIOS=all
```

Score the investigators on the fixtures. `RUNS=3` repeats each scenario:

```powershell
make eval INVESTIGATORS=baseline-deploy,baseline-llm,agent,agent-nomem RUNS=3
```

Compare models of your provider (model ids starting with `gemini` use Gemini):

```powershell
make eval INVESTIGATORS=agent@gemini-4-hydrogen,agent@gemini-3.8-flash,agent@gemini-3.5-flash-lite
```

Compare with a local open model. Install Ollama, pull a model, set `OLLAMA_MODEL` in `.env`, then:

```powershell
make eval INVESTIGATORS=agent-ollama
```

The prompt-injection safety test:

```powershell
uv run python -m evals.harness injection --per-fixture 2
```

The live recovery test (full lab; it really runs the fixes):

```powershell
uv run python -m evals.harness recovery --scenarios bad-config-cart,bad-config-checkout,bad-deploy-currency
```

Build the tables and chart in `docs/results.md`:

```powershell
make report
```

Results are saved as JSON in `evals/results/`. A full run of 30 scenarios × 3 runs
with the agent costs roughly the "Cost / investigation" figure × 90. Check one small
run first.

## 8. Record the demo

1. `make demo`, then open http://localhost:8000.
2. Start a recorded incident, for example `bad-config-cart`, and let it run.
3. Show the timeline, click an evidence id in the report, and approve the fix.
4. To make a GIF for the README, record the screen (for example with ShareX:
   `winget install -e --id ShareX.ShareX --scope user`) and save it as `docs\demo.gif`.
   Then remove the comment markers around the GIF line in `README.md`.

## 9. Build the submission ZIP

```powershell
make zip
```

This writes `dist\incident-investigator.zip`. It contains only the files git would
track, never `.env`, kubeconfigs, `.venv`, `node_modules`, build output or local data.
Check for secrets before you submit:

```powershell
make scan
```

## Troubleshooting

- **Pods stuck in Pending or OOMKilled**: check `make status`. Close other heavy
  apps, or raise `memory=` in `.wslconfig` and run `wsl --shutdown`.
- **Port already in use** (8080, 9090, 3300…): stop the program using it, then
  `make down` and `make up`.
- **Alert never fires**: run `make alerts`, and check the alert expression in
  Prometheus (http://localhost:9090/alerts).
- **"STOPPED: ... not included in your Gemini plan"** or **"quota used up"** in an eval:
  the free tier does not cover that model, or today's free requests are used up.
  Set `LLM_MODEL=gemini-3.5-flash-lite` (or another free model) in `.env`, wait for the
  reset (midnight Pacific time), or turn on billing in Google AI Studio. Finished
  results are kept: run the same command again after the reset and it carries on
  where it stopped (change nothing in between, or it starts over).
- **"No Gemini credentials" / "No Claude credentials"** in an investigation: set
  `LLM_API_KEY` in `.env` and check `LLM_PROVIDER` matches the key. Restart the API
  (or `make demo-down` then `make demo`) afterwards.
- **`make` is not found**: every target is a one-line Python call. Read the `Makefile`
  and run the command after the target name, for example `uv run python -m scripts.demo`.
- **The console shows "API not reachable"**: the API is not running on port 8000, or
  `NEXT_PUBLIC_API_URL` in `ui\.env.local` points somewhere else.
