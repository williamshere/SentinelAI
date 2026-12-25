"""Verify the project and optionally test, build, or launch SentinelAI."""

from __future__ import annotations

import argparse
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent
REQUIRED_FILES = (
    "app.py",
    "config.py",
    "sentinel.spec",
    "build_exe.py",
    "core/compute.py",
    "core/settings.py",
    "sensors/cpu.py",
    "ui/dashboard.py",
    "tests/test_sensors.py",
)


def find_python() -> Path:
    suffix = (
        Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    )
    for name in (".venv313", ".venv", "pyside6_env"):
        candidate = PROJECT_ROOT / name / suffix
        if candidate.is_file():
            return candidate
    executable = shutil.which("python3") or shutil.which("python")
    if executable:
        return Path(executable)
    raise FileNotFoundError("Python interpreter not found.")


def run(command: list[str]) -> int:
    return subprocess.run(command, cwd=PROJECT_ROOT).returncode


def launch_elevated(python: Path) -> int:
    if os.name != "nt":
        raise OSError("Elevated launch is only supported on Windows.")
    result = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        str(python),
        subprocess.list2cmdline([str(PROJECT_ROOT / "app.py")]),
        str(PROJECT_ROOT),
        1,
    )
    return 0 if result and int(result) > 32 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-standalone", action="store_true")
    parser.add_argument("--run-tests", action="store_true")
    parser.add_argument("--launch-app", action="store_true")
    parser.add_argument("--elevated", action="store_true")
    args = parser.parse_args()

    try:
        python = find_python()
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    version = subprocess.check_output(
        [str(python), "-c", "import sys; print(sys.version.split()[0])"],
        text=True,
        cwd=PROJECT_ROOT,
    ).strip()
    print(f"Using Python: {python} ({version})")

    missing = [path for path in REQUIRED_FILES if not (PROJECT_ROOT / path).is_file()]
    if missing:
        print(f"ERROR: missing required files: {', '.join(missing)}", file=sys.stderr)
        return 1

    if args.run_tests and run([str(python), "-m", "pytest"]) != 0:
        return 1
    if args.build_standalone and run([str(python), "build_exe.py"]) != 0:
        return 1
    if args.launch_app:
        if args.elevated:
            return launch_elevated(python)
        return run([str(python), "app.py"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
