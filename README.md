# SentinelAI

SentinelAI is a local-first Windows hardware telemetry dashboard. It monitors CPU, RAM, disk, and NVIDIA GPU in real time, logs snapshots to a local SQLite database, fires threshold alerts with hysteresis + time debouncing, tracks gaming sessions, and can consult a local LLM (LM Studio or Ollama) for hardware diagnostics. No telemetry ever leaves the machine — there is no cloud account, no analytics, and no network calls except to `localhost` when you ask the AI something.

SentinelAI is configured for low-impact monitoring: telemetry refreshes every two seconds, database snapshots every 30 seconds, WMI sensor scans are cached for 15 seconds, and automatic local-LLM diagnostics are off by default.

## Features

- **Live telemetry** — CPU usage/frequency/temperature/power, RAM, disk, GPU usage/temperature/VRAM/power/clocks, and NVMe SMART health, refreshed every 2 s.
- **Process monitor** — live per-process CPU and resident memory usage, sorted by CPU and refreshed every 5 s.
- **Threshold alerts** — edge-triggered warnings/criticals with hysteresis and a 60-second debounce, delivered as desktop toasts and persisted to SQLite. Alerting keeps running when the app is minimized to the system tray.
- **Weighted PC Health Score** — 40% thermals, 30% RAM/disk, 30% thermal headroom, recomputed every tick.
- **Predictive maintenance** — generic-reference cooling efficiency, GPU hotspot spread, and an explicitly rough SSD lifespan estimate when SMART wear data is available. SMART-unavailable readings remain unknown rather than being presented as healthy.
- **Game Mode** — automatic detection of 25+ game executables (foreground-window check + throttled process scan, ~zero in-game overhead), Do-Not-Disturb alert suppression while gaming, and post-session reports (duration, peak temps, throttle events). Manual toggle available; turning it off returns to automatic detection.
- **Ask Sentinel AI chat** — conversational diagnostics with live telemetry injected as context. Uses LM Studio (port 1234) or Ollama (port 11434) when available, with an instant offline heuristic engine otherwise.
- **Driver audit** — enumerates installed drivers (GPU, chipset, audio, network, storage) through Python WMI bindings, plus one-click PnP rescan and Device Manager.
- **Windows auto-start** — optional launch-minimized-to-tray on login (registry-based).
- **Background-first design** — closing the window tucks the app into the system tray; telemetry, DB logging, and alerting continue. Sensors degrade gracefully (no NVIDIA GPU, no admin rights, unreachable LLM server).

## Run on Windows

Use Python 3.11–3.13. Python 3.14 is not supported by this project because the installed Qt bindings crash during import on that interpreter.

```console
uv venv --python 3.13 .venv313
uv pip install --python .\.venv313\Scripts\python.exe -r Requirements.txt
.\.venv313\Scripts\python.exe app.py
```

After setup, run `.\.venv313\Scripts\python.exe run_sentinel.py` to launch the app with the supported virtual environment.

To install the development dependency (pytest) and run the test suite:

```console
uv pip install --python .\.venv313\Scripts\python.exe -r requirements-dev.txt
.\.venv313\Scripts\python.exe -m pytest
```

Keep local LLM inference manual unless the computer has confirmed spare CPU/GPU/RAM capacity; set `AUTO_DIAGNOSTICS_ENABLED = True` in `config.py` only if automatic analysis is desired.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:03a9302eeec7ef98e8d88d198e3b5f810ea9bdad1984358c42dfec664f9451a5 -->

To build a standalone `.exe`, see `docs/PACKAGING_GUIDE.md` (or run `python build_exe.py`, which wraps PyInstaller via `sentinel.spec`).

For CPU/GPU workloads, saved settings, thermal controls, and result export, see [Compute Lab](docs/COMPUTE_LAB.md).

<!-- /coderabbit-ai-generated:v1 -->

## Dashboard panels

| View | What you see |
|---|---|
| **Overview** | Metric cards (CPU / RAM / Disk / GPU / Network) with live values and progress bars, Quick Tools bar, PC Health Score, live telemetry chart, recent alerts timeline, AI diagnostics card, threat & incident feed |
| **Threats** | Active threat & incident feed |
| **Logs** | Full event journal (telemetry notes, diagnostics runs, alerts) |
| **Alerts** | Historical + active threshold violations, loaded from SQLite |
| **Ask Sentinel** | Chat with the local model; telemetry, predictive data, recent sessions, and alerts are injected as context automatically |
| **Settings** | Live saved controls (`settings.json` for intervals, thresholds, and Compute Lab limits), hardware architecture, AI engine status, auto-start toggle, driver audit |
| **History** | Long-range telemetry trends queried from SQLite with gaming session markers, summary stats, and CSV export |
| **Processes** | Live per-process CPU and resident memory usage |
| **Compute Lab** | Timed CPU, GPU (OpenCL), or combined throughput workloads with live usage charts, thermal safety limits, and JSON result export |

## Configuration (`config.py` and `settings.json`)

`config.py` supplies the baseline defaults in one place: refresh intervals (`UI_REFRESH_INTERVAL_MS`, `DB_LOG_INTERVAL_MS`), WMI cache (`WMI_SENSOR_INTERVAL_SECONDS`), alert thresholds (`THRESHOLDS`), debounce (`ALERT_DEBOUNCE_SECONDS`), snapshot retention (`RETENTION_DAYS`, auto-pruned on startup), auto-diagnostics (`AUTO_DIAGNOSTICS_ENABLED`, `AUTO_DIAG_COOLDOWN_SECONDS`), and the local-LLM backend (`LLM_BACKEND`: `"auto"` tries LM Studio on `:1234`, then Ollama on `:11434`; `OLLAMA_MODEL`, `OLLAMA_TIMEOUT_SECONDS`).

Runtime preferences saved from **Settings** are stored in `settings.json` next to `app.py` (or next to `SentinelAI.exe` in packaged builds) and take precedence over `config.py` defaults for monitoring/snapshot intervals, alert thresholds, and Compute Lab duration/worker/duty-cycle/temperature limits. Invalid or missing `settings.json` falls back cleanly to `config.py` defaults.

Optional `HARDWARE_PROFILE` values in `config.py` let you supply CPU, motherboard, cooler, GPU, and storage models when sensors cannot detect them. The rough SSD lifespan estimate uses configurable `SSD_RATED_TBW_ESTIMATE` and `SSD_DAILY_WRITE_GB_ESTIMATE` assumptions; set these to match the drive and typical workload, and treat any resulting projection as approximate.

For AI answers, start the LM Studio local server with a model available, or start Ollama and install the configured `OLLAMA_MODEL`. If LM Studio requires authentication, set the `LM_STUDIO_API_KEY` environment variable (or run `.\.venv313\Scripts\python.exe set_lm_token.py`) before launching SentinelAI. If neither server responds, the app identifies the connection problem and provides rule-based guidance instead. Administrator access alone does not provide CPU temperature readings: LibreHardwareMonitor must also be running with its sensor interface available.

## Project structure

```
app.py               Entry point → ui.dashboard.main() (and --compute-worker)
config.py            Baseline defaults & path resolution (source + frozen exe)
sentinel.spec        PyInstaller build spec (--onedir, --onefile, --debug-console)
build_exe.py         Python packaging pipeline wrapper
run_sentinel.py      Python launcher (.venv313 / .venv / pyside6_env)
set_lm_token.py      Save and test LM_STUDIO_API_KEY through Python
sync_updates.py      File verification, pytest, build, and launch helper
sensors/             cpu, gpu, ram, disk, network, processes, storage_health —
                     each returns a dict and degrades gracefully when unavailable
core/                autostart, compute, driver_manager, game_mode, settings,
                     utilities
database/            SQLite manager (telemetry snapshots, alerts, gaming sessions,
                     hardware baselines, predictive events)
ai/                  analyzer, chat_engine, health, llm, predictive, prompts,
                     recommendations
ui/                  dashboard (all views), chart_widget, alert_manager,
                     preferences, stress_lab, theme
tests/               pytest suite (Windows-only tests skip cleanly elsewhere)
assets/              sentinel.ico
docs/                COMPUTE_LAB.md, PACKAGING_GUIDE.md, security_ideas.md
```

## Privacy posture

Local-first by design: SQLite database, logs, and config all live next to the app. The only network traffic the app ever initiates is `http://127.0.0.1:1234` / `:11434` when you use the AI chat or diagnostics with a local model server running. There is no telemetry upload, analytics, or update phoning-home.

## License

Copyright (c) 2026 Erik Williams. All rights reserved. Proprietary — see [LICENSE](LICENSE) for details.

## Code signing policy

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

- Committers and reviewers: [@williamshere](https://github.com/williamshere)
- Approvers: [@williamshere](https://github.com/williamshere)

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.
