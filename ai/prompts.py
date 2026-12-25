"""Prompt templates for local LLM hardware diagnostics."""

import os
import platform
from .llm import safe_float

try:
    from config import HARDWARE_PROFILE
except ImportError:
    HARDWARE_PROFILE = {}

SYSTEM_DIAGNOSTIC_PROMPT = (
    "You are Sentinel AI, an expert real-time hardware diagnostics and system "
    "security engine.\n"
    "Analyze the supplied telemetry for the user's computer. Use only component "
    "details explicitly provided in the hardware profile or telemetry. If a "
    "component model or limit is unknown, say so and avoid model-specific claims or "
    "unsupported thresholds.\n"
    "\n"
    "Analyze the provided telemetry metrics and produce a concise, professional "
    "diagnostic assessment in the following format:\n"
    "1. OVERALL ASSESSMENT: One sentence summarizing current hardware stability and "
    "threat level.\n"
    "2. ROOT-CAUSE HYPOTHESIS: Specific explanation of any elevated metrics, thermal "
    "behavior, or resource saturation.\n"
    "3. RECOMMENDED ACTIONS: 2-3 prioritized, technical, actionable remediation "
    "steps (e.g. fan curves, background PID termination, undervolting check, storage "
    "pruning).\n"
    "\n"
    "Maintain a direct, highly technical, and concise tone without conversational "
    "fluff.\n"
)


def hardware_profile_lines(
    metrics: dict, storage_health: dict | None = None
) -> list[str]:
    """Build a hardware profile from explicit config overrides and live sensor data."""
    gpu = metrics.get("gpu") or {}
    ram = metrics.get("ram") or {}
    profile = HARDWARE_PROFILE if isinstance(HARDWARE_PROFILE, dict) else {}

    cpu_model = (
        str(profile.get("cpu") or "").strip()
        or str(os.environ.get("PROCESSOR_IDENTIFIER") or "").strip()
        or str(platform.processor() or "").strip()
    )
    detected_gpu = str(gpu.get("name") or "").strip()
    gpu_model = (
        detected_gpu
        if gpu.get("available")
        and detected_gpu
        and detected_gpu.casefold() not in {"gpu", "unknown", "unknown nvidia gpu"}
        else str(profile.get("gpu") or "").strip()
    )
    storage_health = storage_health or {}
    detected_storage = str(storage_health.get("model") or "").strip()
    storage_model = (
        detected_storage
        if storage_health.get("available")
        and detected_storage.casefold()
        not in {"windows storage device", "storage smart unavailable", "unknown"}
        else str(profile.get("storage") or "").strip()
    )
    ram_total = safe_float(ram.get("total"))
    components = [
        ("CPU", cpu_model),
        ("Motherboard", str(profile.get("motherboard") or "").strip()),
        ("CPU cooler", str(profile.get("cpu_cooler") or "").strip()),
        ("GPU", gpu_model),
        ("Memory", f"{ram_total / (1024**3):.1f} GB" if ram_total > 0 else ""),
        ("Storage", storage_model),
    ]
    lines = [
        "### HARDWARE PROFILE (detected or configured; unknown details are omitted)"
    ]
    lines.extend(f"- {name}: {value}" for name, value in components if value)
    if len(lines) == 1:
        lines.append("- No component model details are available.")
    return lines


def build_telemetry_prompt(
    metrics: dict,
    alerts: list | None = None,
    health_score: dict | None = None,
    trigger_reason: str | None = None,
) -> str:
    (
        "Constructs a compact, structured prompt payload from telemetry, alerts, and "
        "optional trigger event."
    )
    cpu = metrics.get("cpu") or {}
    ram = metrics.get("ram") or {}
    disk = metrics.get("disk") or {}
    gpu = metrics.get("gpu") or {}

    prompt_lines = []

    if trigger_reason:
        prompt_lines.append("### 🚨 TRIGGERING CRITICAL ANOMALY EVENT")
        prompt_lines.append(f"CRITICAL BREACH: {trigger_reason}")
        prompt_lines.append(
            (
                "IMMEDIATE ACTION REQUIRED: Prioritize diagnosing "
                "the root cause of this specific anomaly."
            )
        )
        prompt_lines.append("")

    cpu_usage = safe_float(cpu.get("usage"))
    cpu_freq = safe_float(cpu.get("frequency"))
    cpu_temp = safe_float(cpu.get("temperature"))
    cpu_power = safe_float(cpu.get("power_watts"))
    ram_pct = safe_float(ram.get("percent"))
    ram_used = safe_float(ram.get("used"))
    ram_total = safe_float(ram.get("total"))
    disk_pct = safe_float(disk.get("percent"))
    disk_mount = disk.get("mount") or "/"

    prompt_lines.extend(
        [
            "### CURRENT SYSTEM TELEMETRY SNAPSHOT",
            f"- CPU Usage: {cpu_usage:.1f}% | Clock: {cpu_freq:.0f} MHz",
            f"- CPU Temp: {cpu_temp:.1f}°C | Power: {cpu_power:.1f} W",
            f"- CPU temperature source: {cpu.get('temp_source') or 'unknown'}; "
            f"power source: {cpu.get('power_source') or 'unknown'}. Estimates are "
            f"not measurements.",
            (
                f"- Memory (RAM): {ram_pct:.1f}% used "
                f"({ram_used / (1024**3):.1f} / {ram_total / (1024**3):.1f} GB)"
            ),
            f"- Disk: {disk_pct:.1f}% capacity ({disk_mount})",
        ]
    )
    prompt_lines.extend(
        hardware_profile_lines(metrics, storage_health=metrics.get("storage_health"))
    )

    if gpu.get("available"):
        gpu_usage = safe_float(gpu.get("usage"))
        gpu_temp = safe_float(gpu.get("temperature"))
        gpu_clock = safe_float(gpu.get("clock_mhz"))
        vram_used = safe_float(gpu.get("vram_used"))
        vram_total = safe_float(gpu.get("vram_total"))
        gpu_power = safe_float(gpu.get("power_watts"))
        prompt_lines.append(
            (
                f"- GPU: {gpu.get('name') or 'NVIDIA GPU'} | Usage: {gpu_usage:.0f}% | "
                f"Temp: {gpu_temp:.0f}°C | Clock: {gpu_clock:.0f} MHz"
            )
        )
        prompt_lines.append(
            (
                f"- VRAM: {vram_used / (1024**3):.1f} / "
                f"{vram_total / (1024**3):.1f} GB | Board Power: {gpu_power:.0f} W"
            )
        )
    else:
        prompt_lines.append("- GPU: Sensor telemetry unavailable or inactive.")

    if health_score:

        def _fmt_pct(val) -> str:
            return f"{val}%" if val is not None else "N/A"

        prompt_lines.append(
            (
                f"- Composite PC Health Score: "
                f"{health_score.get('total_score', 0)}/100 "
                f"({health_score.get('status') or 'Unknown'})"
            )
        )
        prompt_lines.append(
            f"  (Thermal: {_fmt_pct(health_score.get('thermal_score'))}, "
            f"Memory/Storage: {_fmt_pct(health_score.get('memory_storage_score'))}, "
            f"Headroom: {_fmt_pct(health_score.get('headroom_score'))})"
        )

    if alerts:
        prompt_lines.append("\n### RECENT ALERTS & ANOMALIES (Trailing Window)")
        for a in alerts[:5]:
            ts = a.get("timestamp", "")
            sev = str(a.get("severity") or "info").upper()
            msg = a.get("message", "")
            prompt_lines.append(f"- [{sev}] {ts}: {msg}")
    else:
        prompt_lines.append(
            "\n### RECENT ALERTS: None. All other "
            "monitored sensors within baseline bounds."
        )

    prompt_lines.append("\nProvide concise diagnostic evaluation now:")
    return "\n".join(prompt_lines)

