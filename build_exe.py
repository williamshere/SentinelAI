"""
build_exe.py - Build Automation Pipeline for Sentinel AI.
Executes PyInstaller packaging, validates environment dependencies, generates
native application icons, avoids Google Drive sync file locks, and prepares the
standalone Windows distribution.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def print_step(title: str):
    print(f"\n{'=' * 65}")
    print(f" [*] {title}")
    print(f"{'=' * 65}")


def ensure_icon(assets_dir: Path) -> Path | None:
    """Verifies or generates a high-DPI Windows application icon (.ico)."""
    ico_path = assets_dir / "sentinel.ico"
    if ico_path.exists():
        print(f" [OK] Existing icon found: {ico_path}")
        return ico_path

    print(" [*] Generating native multi-resolution Sentinel AI icon...")
    assets_dir.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image, ImageDraw

        sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        images = []
        for w, h in sizes:
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)

            # Outer shield
            m = w * 0.08
            sw = w - 2 * m
            sh = h - 2 * m
            outer = [
                (m, m + sh * 0.2),
                (m + sw * 0.5, m),
                (m + sw, m + sh * 0.2),
                (m + sw, m + sh * 0.65),
                (m + sw * 0.5, m + sh),
                (m, m + sh * 0.65),
            ]
            draw.polygon(outer, fill=(2, 132, 199, 255), outline=(56, 189, 248, 255))

            # Inner crest
            im = w * 0.18
            isw = w - 2 * im
            ish = h - 2 * im
            inner = [
                (im, im + ish * 0.2),
                (im + isw * 0.5, im),
                (im + isw, im + ish * 0.2),
                (im + isw, im + ish * 0.65),
                (im + isw * 0.5, im + ish),
                (im, im + ish * 0.65),
            ]
            draw.polygon(inner, fill=(16, 24, 40, 255), outline=(2, 132, 199, 200))

            # Center core
            rad = w * 0.12
            cx, cy = w * 0.5, h * 0.5
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(56, 189, 248, 255))
            images.append(img)

        images[-1].save(ico_path, format="ICO", sizes=sizes)
        print(f" [OK] Generated multi-resolution icon at: {ico_path}")
    except Exception as e:
        print(f" [!] Pillow icon generation skipped ({e}). Executable will use default icon.")

    return ico_path if ico_path.exists() else None


def ensure_pyinstaller():
    """Ensures PyInstaller and Pillow are installed in the active environment."""
    missing = []
    try:
        import PyInstaller
        print(f" [OK] PyInstaller version: {PyInstaller.__version__}")
    except ImportError:
        missing.append("pyinstaller>=6.4.0")

    try:
        import PIL  # noqa: F401
        print(" [OK] Pillow is available")
    except ImportError:
        missing.append("Pillow>=10.0")

    if missing:
        print(f" [!] Installing missing build dependencies ({', '.join(missing)}) via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


def check_dependencies():
    """Verifies that Python version, PyInstaller, Pillow, and runtime packages are compatible."""
    print_step("Checking Build Dependencies")
    print(f"Python Executable: {sys.executable}")
    print(f"Python Version: {sys.version.split()[0]}")

    v = sys.version_info[:2]
    if v < (3, 11) or v >= (3, 14):
        print(
            f" [ERROR] Unsupported Python {sys.version.split()[0]} detected! "
            "Sentinel AI requires Python 3.11 - 3.13 (PySide6 bindings crash on Python 3.14+ on Windows)."
        )
        print("         Please use Python 3.11 - 3.13 (.venv313) to package Sentinel AI.")
        sys.exit(1)

    ensure_pyinstaller()

    try:
        import PySide6
        print(f" [OK] PySide6 version: {PySide6.__version__}")
    except ImportError:
        print(" [WARNING] PySide6 not installed in current environment!")


def resolve_work_dir(custom_workpath: str | None = None) -> Path | None:
    """Resolves the PyInstaller work directory, avoiding cloud-sync locks when needed."""
    if custom_workpath:
        return Path(custom_workpath).resolve()

    root_str = str(PROJECT_ROOT).lower()
    is_cloud_synced = any(cloud in root_str for cloud in ("google drive", "my drive", "onedrive", "dropbox"))
    if not is_cloud_synced:
        return None

    print(" [!] Detected cloud-synchronized working directory (Google Drive/OneDrive).")
    print("     Redirecting PyInstaller temporary workpath to local temp directory to prevent [WinError 32] file locks.")
    local_app_data = os.environ.get("LOCALAPPDATA")
    temp_root = Path(local_app_data) / "Temp" if local_app_data else Path(tempfile.gettempdir())
    return temp_root / "SentinelAI_build_work"


def _write_debug_launcher(dist_dir: Path, debug_console: bool):
    """Creates a diagnostic launcher script whose instructions match the build mode."""
    debug_bat = dist_dir / "Run_Debug_Console.bat"
    lines = [
        "@echo off",
        "title Sentinel AI - Diagnostic Launcher",
        'cd /d "%~dp0"',
    ]
    if debug_console:
        lines.extend([
            "echo Starting Sentinel AI with diagnostic console enabled...",
            "SentinelAI.exe %*",
            "echo.",
            "echo Sentinel AI exited with code %errorlevel%.",
            "pause",
        ])
    else:
        lines.extend([
            "echo Note: This build uses console=False ^(windowed GUI subsystem^).",
            "echo Live stdout/stderr requires rebuilding with: python build_exe.py --debug-console",
            "echo Launching SentinelAI.exe ^(check logs\\ for persisted log files if configured^)...",
            "SentinelAI.exe %*",
            "if %errorlevel% neq 0 (",
            "    echo Sentinel AI exited with error code %errorlevel%.",
            "    pause",
            ")",
        ])
    debug_bat.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_build(
    onefile: bool = False,
    clean: bool = True,
    custom_workpath: str | None = None,
    debug_console: bool = False,
):
    """Executes the PyInstaller build via sentinel.spec."""
    assets_dir = PROJECT_ROOT / "assets"
    ico_path = ensure_icon(assets_dir)
    if ico_path and ico_path.exists():
        print(f" [*] Using application icon: {ico_path}")
    else:
        print(" [!] No .ico file found in assets/; PyInstaller will use the default Windows icon.")

    spec_file = PROJECT_ROOT / "sentinel.spec"
    if not spec_file.exists():
        raise FileNotFoundError(f"Missing build spec file: {spec_file}")

    print_step("Executing PyInstaller Compilation")
    work_dir = resolve_work_dir(custom_workpath)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
    ]

    if clean:
        cmd.append("--clean")
    cmd.append("--noconfirm")

    if work_dir:
        work_dir.mkdir(parents=True, exist_ok=True)
        cmd.append(f"--workpath={work_dir}")
        print(f" [*] Build Cache Workpath: {work_dir}")

    mode_label = "Single Portable Executable (--onefile)" if onefile else "Standard Directory Distribution (--onedir)"
    console_label = "enabled (--debug-console)" if debug_console else "disabled (windowed)"
    print(f" [*] Target Mode: {mode_label}")
    print(f" [*] Diagnostic Console: {console_label}")
    cmd.append(str(spec_file))

    env = os.environ.copy()
    env["SENTINEL_ONEFILE"] = "1" if onefile else "0"
    env["SENTINEL_DEBUG_CONSOLE"] = "1" if debug_console else "0"

    print(f"Command: {' '.join(cmd)}")
    subprocess.check_call(cmd, cwd=str(PROJECT_ROOT), env=env)

    # Post-build packaging adjustments apply only to --onedir layout
    dist_dir = PROJECT_ROOT / "dist" / "SentinelAI"
    if not onefile and dist_dir.exists():
        print_step("Configuring Runtime Directory Layout")
        (dist_dir / "database").mkdir(exist_ok=True)
        (dist_dir / "logs").mkdir(exist_ok=True)
        if assets_dir.exists():
            shutil.copytree(assets_dir, dist_dir / "assets", dirs_exist_ok=True)
        _write_debug_launcher(dist_dir, debug_console=debug_console)
        print(f" [OK] Writable runtime folders configured in: {dist_dir}")

    print_step("Build Complete")
    exe_target = (
        PROJECT_ROOT / "dist" / "SentinelAI.exe"
        if onefile
        else PROJECT_ROOT / "dist" / "SentinelAI" / "SentinelAI.exe"
    )
    if exe_target.exists():
        size_mb = exe_target.stat().st_size / (1024 * 1024)
        print(f" [SUCCESS] Output Executable: {exe_target}")
        print(f" File Size: {size_mb:.2f} MB")
    else:
        print(f" [SUCCESS] Build completed in: {PROJECT_ROOT / 'dist'}")


def main():
    parser = argparse.ArgumentParser(description="Sentinel AI PyInstaller Packaging Pipeline")
    parser.add_argument("--onefile", action="store_true", help="Compile as a single standalone executable")
    parser.add_argument("--debug-console", action="store_true", help="Attach a diagnostic console window to the executable")
    parser.add_argument("--no-clean", action="store_true", help="Skip cleaning temporary build caches")
    parser.add_argument("--workpath", type=str, default=None, help="Custom path for temporary build files to avoid cloud sync locks")
    args = parser.parse_args()

    check_dependencies()
    run_build(
        onefile=args.onefile,
        clean=not args.no_clean,
        custom_workpath=args.workpath,
        debug_console=args.debug_console,
    )


if __name__ == "__main__":
    main()
