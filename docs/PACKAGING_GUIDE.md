# Sentinel AI - Standalone Windows Packaging Guide (.exe Pipeline)

This guide details the build and distribution pipeline for packaging Sentinel AI into a standalone Windows executable (`SentinelAI.exe`) using PyInstaller.

---

## 1. Architecture Overview

Sentinel AI relies on a combination of Qt6 UI widgets (`PySide6`), hardware sensor bindings (`pynvml` / `gpustat` for NVIDIA GPUs), Windows native management APIs (`wmi`, `win32com`, `pythoncom`), and SQLite persistence.

To guarantee zero dependencies on the target Windows system, the build pipeline (`build_exe.py` + `sentinel.spec`) bundles:
* **Python Runtime**: Python 3.11–3.13 embedded interpreter.
* **Qt6 Platform Plugins**: Complete PySide6 dynamic libraries, Windows platform plugins (`qwindows.dll`), and styles.
* **Hardware Sensors & COM DLLs**: `nvml.dll` loader, WMI COM interfaces, process telemetry drivers, and optional `pyopencl`/`numpy` compute libraries when installed before packaging.
* **Local Assets & Config**: Custom multi-resolution application icon (`assets/sentinel.ico`) and default configuration (`config.py`, compiled into the frozen Python archive).
* **Persistent Storage**: Writable `database/`, `logs/`, and `settings.json` (which overrides `config.py` defaults at runtime) stored next to the executable (`BASE_DIR`).

---

## 2. Build Prerequisites

Ensure the following tools are installed in your Windows environment:
* Python 3.11–3.13 (Python 3.13 in `.venv313` recommended, with `Add Python to PATH` enabled if using system Python). Python 3.14+ is **not** supported because PySide6 Qt bindings crash on Windows.
* Microsoft Visual C++ Redistributable (2015–2022).
* Virtual environment (`.venv313`, `.venv`, or `pyside6_env`) with required runtime and build dependencies:
  ```powershell
  uv pip install --python .\.venv313\Scripts\python.exe -r Requirements.txt
  uv pip install --python .\.venv313\Scripts\python.exe pyinstaller Pillow
  ```
  (Or with standard `pip`: `pip install -r Requirements.txt` and `pip install -e ".[build]"`.)

---

## 3. Quick-Start Compilation

### Method A: One-Click Batch Script (Recommended)
Simply double-click `build_windows_exe.bat` or run it from PowerShell:
```cmd
build_windows_exe.bat
```
Pass `--no-pause` for non-interactive/CI runs, or `--onefile` / `--debug-console` as needed. The script will:
1. Detect and activate `.venv313`, `.venv`, or `pyside6_env` (in that order).
2. Validate Python 3.11–3.13 before installing any packages.
3. Verify PyInstaller and Pillow installation.
4. Execute `build_exe.py` using `sentinel.spec`, rendering `assets/sentinel.ico` if missing and preparing `--onedir` writable folders.

### Method B: Manual Python CLI
Run `build_exe.py` directly with Python (all modes use `sentinel.spec`):
```powershell
# Standard Directory Distribution (Recommended: fast launch, modular)
python build_exe.py

# Single Portable Executable (--onefile)
python build_exe.py --onefile

# Windowed build vs. Diagnostic Console build (--debug-console)
python build_exe.py --debug-console
```

---

## 4. Distribution Formats: Directory vs. Single File

| Feature | Standard Distribution (`--onedir`, default) | Portable Single File (`--onefile`) |
| :--- | :--- | :--- |
| **Output Location** | `dist/SentinelAI/SentinelAI.exe` | `dist/SentinelAI.exe` |
| **Launch Speed** | **Instant (< 0.5s)** | 3–6s (unpacks to `%TEMP%` on each boot) |
| **Hardware Driver Loading** | Direct file access; highest reliability | Unpacks C-extensions dynamically |
| **Database, Logs & Settings** | Stored permanently in `dist/SentinelAI/` | Stored next to `SentinelAI.exe` (`BASE_DIR`, separate from `_MEIPASS` temp unpack dir) |
| **Best Used For** | Daily desktop use, Windows Auto-Start, pinned taskbar | USB flash drives, quick portable demonstrations |

*Recommendation*: For daily desktop use on multi-core CPUs and discrete GPUs, use the default `--onedir` format in `dist/SentinelAI/`.

---

## 5. Elevated Privileges & Hardware Sensors

Sentinel AI can read motherboard and CPU thermal telemetry from LibreHardwareMonitor / OpenHardwareMonitor WMI namespaces when available:
* **Running as Administrator with LibreHardwareMonitor**:
  Administrator access alone does **not** provide CPU temperature or package power readings—a sensor provider such as LibreHardwareMonitor must also be running with its WMI sensor interface active. Sentinel AI only queries those WMI namespaces when elevated so standard-user sessions do not incur repeated failed COM calls.
* **Running as Standard User (or without LibreHardwareMonitor)**:
  Sentinel AI operates in graceful fallback mode: CPU utilization, memory, disk, network, and NVIDIA GPU telemetry (via NVML) remain available, while CPU temperature/power fall back to clearly labeled estimates or unavailable states.

---

## 6. Windows System Integration & Auto-Start

The compiled `SentinelAI.exe` integrates natively with the Windows Shell:
* **System Tray Minimization**: Closing or minimizing the window tucks Sentinel AI into the Windows notification tray.
* **Auto-Start on Boot**: Inside **Settings ⚙️**, clicking **"Enable Auto-Start on Boot"** writes the exact executable path (`dist\SentinelAI\SentinelAI.exe --minimized`) to `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
* **Diagnostic Console (`--debug-console`)**: Standard builds use `console=False` (no stdout/stderr console window). To inspect live background sensor output or debug Ollama / LM Studio connections in a console window, rebuild with `python build_exe.py --debug-console` and run `dist/SentinelAI/Run_Debug_Console.bat` (or launch `SentinelAI.exe` from a terminal).

---

## 7. Troubleshooting

* **Windows SmartScreen / Antivirus Warning**:
  Because locally compiled binaries do not contain an expensive commercial code-signing certificate, Windows SmartScreen may show *"Windows protected your PC"*. Click **"More info"** -> **"Run anyway"**.
* **Missing `qwindows.dll` Platform Plugin**:
  If moving the `.exe` out of `dist/SentinelAI/`, ensure the entire folder contents (including `_internal/` or Qt plugins) remain together.
