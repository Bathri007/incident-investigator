"""Build the submission ZIP: dist/incident-investigator.zip

  uv run python -m scripts.make_zip        (same as: make zip)

Takes the files git would track (committed or new, minus everything in .gitignore),
then removes anything on a second, hard-coded deny list: .env files, kubeconfigs,
virtual environments, node_modules, build output, local data and very large files.
The script fails if a denied file would still end up in the ZIP.

Two exceptions: the demo video (docs/demo-video.mp4) may exceed the size limit, and
a local, git-ignored dist/"Project Explanation.pdf" (it holds the demo access code, so it
never goes to GitHub) is added at the top of the ZIP when it exists.
"""

import fnmatch
import subprocess
import sys
import zipfile
from pathlib import PurePosixPath

from scripts.common import REPO_ROOT

OUT = REPO_ROOT / "dist" / "incident-investigator.zip"
MAX_FILE_BYTES = 5 * 1024 * 1024

DENY_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    ".next",
    "out",
    "data",
    ".kube",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
DENY_FILES = [
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*kubeconfig*",
    "*.zip",
    "*.log",
    "*.sqlite",
    "*.db",
    "credentials*.json",
    "id_rsa*",
]
ALLOW_FILES = {".env.example"}
ALLOW_LARGE = {"docs/demo-video.mp4"}
SUMMARY = REPO_ROOT / "dist" / "Project Explanation.pdf"


def candidate_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(p for p in out.split("\0") if p)


def denied(path: str) -> str:
    """Return the reason a path must not ship, or ''."""
    parts = PurePosixPath(path).parts
    if any(part in DENY_DIRS for part in parts[:-1]):
        return "denied folder"
    name = parts[-1]
    if name not in ALLOW_FILES and any(fnmatch.fnmatch(name, pat) for pat in DENY_FILES):
        return "denied file name"
    full = REPO_ROOT / path
    if path not in ALLOW_LARGE and full.is_file() and full.stat().st_size > MAX_FILE_BYTES:
        return "larger than 5 MB"
    return ""


def main() -> int:
    files, skipped = [], []
    for path in candidate_files():
        if not (REPO_ROOT / path).is_file():
            continue  # deleted but not yet committed
        reason = denied(path)
        (skipped if reason else files).append((path, reason))
    OUT.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, _ in files:
            zf.write(REPO_ROOT / path, f"incident-investigator/{path}")
        if SUMMARY.is_file():
            zf.write(SUMMARY, f"incident-investigator/{SUMMARY.name}")
            files.append((SUMMARY.name, ""))
    with zipfile.ZipFile(OUT) as zf:
        leaked = [n for n in zf.namelist() if denied(n.split("/", 1)[1])]
    if leaked:
        OUT.unlink()
        print(f"Refusing to build: denied files {leaked}")
        return 1
    for path, reason in skipped:
        print(f"  skipped {path} ({reason})")
    size_mb = OUT.stat().st_size / 1024 / 1024
    print(f"Wrote {OUT.relative_to(REPO_ROOT)}: {len(files)} files, {size_mb:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
