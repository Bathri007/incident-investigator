# Run the lab locally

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

Edit `.env` and set `GRAFANA_ADMIN_PASSWORD` to a password of your choice. Then:

```powershell
make setup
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

## Troubleshooting

- **Pods stuck in Pending or OOMKilled**: check `make status`. Close other heavy
  apps, or raise `memory=` in `.wslconfig` and run `wsl --shutdown`.
- **Port already in use** (8080, 9090, 3300…): stop the program using it, then
  `make down` and `make up`.
- **Alert never fires**: run `make alerts`, and check the alert expression in
  Prometheus (http://localhost:9090/alerts).
