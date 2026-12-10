# Deploying the public demo

The public demo runs in **replay mode**. The telemetry comes from fixtures recorded
during real fault injections (`evals/fixtures/`). The agent's LLM calls are live, so
a visitor watches a real investigation without needing a Kubernetes cluster.

One container does everything. FastAPI serves the API and the static console,
and jobs run in a thread pool inside it. Without `DATABASE_URL` the data goes into
SQLite and resets on each redeploy, which is fine for a demo.

## Spending protections

Every visitor spends your LLM credits, so the demo has five limits. Set all five:

| Variable | What it does | Suggested |
|---|---|---|
| `DEMO_ACCESS_CODE` | Visitors must type this code to start an investigation. Share it only in your README or with reviewers. | a random word |
| `RATE_LIMIT_PER_HOUR` | Investigations per visitor IP per hour | 5 |
| `MAX_ACTIVE_INVESTIGATIONS` | Investigations running at the same time | 2 |
| `DAILY_BUDGET_USD` | New investigations are refused once today's LLM spend reaches this | 3 |
| `BUDGET_MAX_COST_USD` | Cost cap for a single investigation (the agent escalates when it runs out) | 1.0 |

Also set a spend limit with your LLM provider (Google AI Studio billing for Gemini,
https://platform.claude.com for Claude), as a last line of defence.

In replay mode an approved fix is **simulated**. The demo can never change a real system.

## Option A: Render (simplest)

1. Push the repository to GitHub. Check that `.env` is not in it: `git ls-files .env` must print nothing.
2. Open https://dashboard.render.com, then **New → Blueprint**, and pick the repository.
   Render reads `render.yaml` from the repository root.
3. When Render asks for the values marked `sync: false`, enter:
   - `LLM_API_KEY`: your Gemini API key (`render.yaml` sets `LLM_PROVIDER=gemini`;
     change it to `anthropic` in the dashboard for a Claude key)
   - `DEMO_ACCESS_CODE`: the code visitors will type
   - `ALLOWED_ORIGINS`: the service's own URL, e.g. `https://incident-investigator.onrender.com`
   - the Langfuse values, which you can leave empty
4. Wait for the build (about 5 minutes) and open the URL.

The free plan sleeps after 15 minutes without traffic, so the first visit afterwards takes about a minute.

## Option B: Hugging Face Spaces

1. Create a Space at https://huggingface.co/new-space with **SDK: Docker** and a blank template.
2. Copy the repository into the Space's git repository and replace its `README.md`
   with `deploy/huggingface/README.md`. Its header tells Spaces to use port 8000.
   Run these in PowerShell, starting in the folder that contains `incident-investigator`:

   ```powershell
   git clone https://huggingface.co/spaces/<your-user>/<space-name> hf-space
   ```
   ```powershell
   robocopy incident-investigator hf-space /E /XD .git .venv node_modules .next out data .kube evals\results /XF .env
   ```
   ```powershell
   Copy-Item incident-investigator\deploy\huggingface\README.md hf-space\README.md -Force
   ```
   Then commit and push from `hf-space`.
3. In the Space, open **Settings → Variables and secrets** and add `LLM_API_KEY` and
   `DEMO_ACCESS_CODE` as **secrets**. Add the other limits from the table above as variables.

## Option C: console on Vercel, API elsewhere

The console is a static export, so any static host can serve it.

1. Deploy the API with option A or B.
2. In Vercel, import the repository with **Root Directory** set to `ui`. `ui/vercel.json`
   already sets the build.
3. Set the environment variable `NEXT_PUBLIC_API_URL` to the API URL, e.g. `https://incident-investigator.onrender.com`.
4. Add the Vercel URL to the API's `ALLOWED_ORIGINS` (comma-separated), so the browser may call it.

## Running the full stack yourself

`make demo` starts Postgres (with pgvector), Redis, the API and a worker with Docker
Compose. See `RUN_LOCALLY.md`.

## Live mode (your own cluster only)

Live mode (`DATA_SOURCE=live`) queries a real cluster, and after approval it can run
real `kubectl` actions through the write service account. Run it only on your own
machine against the kind lab. Never expose a live-mode API to the internet.
