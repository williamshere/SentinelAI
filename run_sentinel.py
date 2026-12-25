"""Launch SentinelAI with the first supported project virtual environment."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent
VIRTUAL_ENVS = (".venv313", ".venv", "pyside6_env")


def find_python() -> Path | None:
    suffix = (
        Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    )
    for name in VIRTUAL_ENVS:
        candidate = PROJECT_ROOT / name / suffix
        if candidate.is_file():
            return candidate
    return None


def main() -> int:
    python = find_python()
    if python is None:
        print(
            "SentinelAI needs a Python 3.11-3.13 virtual environment "
            f"({', '.join(VIRTUAL_ENVS)}).",
            file=sys.stderr,
        )
        print("Run the setup commands in README.md first.", file=sys.stderr)
        return 1

    completed = subprocess.run(
        [str(python), str(PROJECT_ROOT / "app.py"), *sys.argv[1:]],
        cwd=PROJECT_ROOT,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
