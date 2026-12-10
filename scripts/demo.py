"""Start the local demo stack with Docker Compose and open the console.

  uv run python -m scripts.demo          (same as: make demo)
  uv run python -m scripts.demo down     stop it (data is kept)

Creates .env from .env.example when missing, and adds a random
POSTGRES_PASSWORD to .env the first time. Nothing secret is printed.
"""

import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser

from scripts.common import REPO_ROOT

ENV = REPO_ROOT / ".env"
URL = "http://localhost:8000"


def ensure_env() -> None:
    if not ENV.exists():
        shutil.copy(REPO_ROOT / ".env.example", ENV)
        print("Created .env from .env.example. Put your LLM_API_KEY in it.")
    text = ENV.read_text(encoding="utf-8")
    if not any(
        line.startswith("POSTGRES_PASSWORD=") and line.strip() != "POSTGRES_PASSWORD="
        for line in text.splitlines()
    ):
        password = secrets.token_urlsafe(24)
        sep = "" if text.endswith("\n") else "\n"
        lines = [line for line in text.splitlines() if not line.startswith("POSTGRES_PASSWORD=")]
        ENV.write_text(
            "\n".join(lines) + f"{sep}\nPOSTGRES_PASSWORD={password}\n", encoding="utf-8"
        )
        print("Added a random POSTGRES_PASSWORD to .env.")


def compose(*args: str) -> int:
    return subprocess.call(["docker", "compose", *args], cwd=REPO_ROOT)


def wait_healthy(timeout: float = 300) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{URL}/api/health", timeout=3) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(3)
    return False


def main() -> int:
    if shutil.which("docker") is None:
        print("Docker is not on PATH. Install Docker Desktop and start it first.")
        return 1
    if sys.argv[1:] == ["down"]:
        return compose("down")
    ensure_env()
    if compose("up", "-d", "--build") != 0:
        return 1
    print("Waiting for the API ...")
    if not wait_healthy():
        print("The API did not start. See: docker compose logs api")
        return 1
    print(f"Console ready: {URL}")
    webbrowser.open(URL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
