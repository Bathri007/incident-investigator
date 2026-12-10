"""Small helpers shared by the command-line scripts."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(REPO_ROOT / ".env")


def setting(name: str, default: str) -> str:
    """Read a setting from the environment (or .env), with a default."""
    return os.environ.get(name) or default


def require_tools(*names: str) -> None:
    """Exit with a clear message if any command-line tool is missing."""
    missing = [n for n in names if shutil.which(n) is None]
    if missing:
        sys.exit(f"Missing tools: {', '.join(missing)}. See RUN_LOCALLY.md for install steps.")


def run(
    cmd: list[str],
    *,
    check: bool = True,
    capture: bool = False,
    stdin: str | None = None,
    show: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command from the repo root and echo it first.

    `show` replaces the echoed command, for commands that hold a secret.
    """
    print(f"$ {show or shlex.join(cmd)}", flush=True)
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        check=check,
        text=True,
        input=stdin,
        capture_output=capture,
    )
