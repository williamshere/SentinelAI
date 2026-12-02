"""Prompt templates for local LLM hardware diagnostics."""

import os
import platform

try:
    from config import HARDWARE_PROFILE
except ImportError:
    HARDWARE_PROFILE = {}

SYSTEM_DIAGNOSTIC_PROMPT = """You are Sentinel AI, an expert real-time hardware diagnostics and system security engine.
Analyze the supplied telemetry for the user's computer. Use only component details explicitly provided in the hardware profile or telemetry. If a component model or limit is unknown, say so and avoid model-specific claims or unsupported thresholds.

Analyze the provided telemetry metrics and produce a concise, professional diagnostic assessment in the following format:
1. OVERALL ASSESSMENT: One sentence summarizing current hardware stability and threat level.
2. ROOT-CAUSE HYPOTHESIS: Specific explanation of any elevated metrics, thermal behavior, or resource saturation.
3. RECOMMENDED ACTIONS: 2-3 prioritized, technical, actionable remediation steps (e.g. fan curves, background PID termination, undervolting check, storage pruning).

Maintain a direct, highly technical, and concise tone without conversational fluff.
"""


def hardware_profile_lines(metrics: dict, storage_health: dict | None = None) -> list[str]:
    """Build a hardware profile from explicit config overrides and live sensor data."""
    cpu = metrics.get("cpu", {})
    gpu = metrics.get("gpu", {})
    ram = metrics.get("ram", {})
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
        and detected_storage.casefold() not in {"windows storage device", "storage smart unavailable", "unknown"}
        else str(profile.get("storage") or "").strip()
    )
    components = [
        ("CPU", cpu_model),
        ("Motherboard", str(profile.get("motherboard") or "").strip()),
        ("CPU cooler", str(profile.get("cpu_cooler") or "").strip()),
        ("GPU", gpu_model),
        ("Memory", f"{ram['total'] / (1024**3):.1f} GB" if ram.get("total") else ""),
        ("Storage", storage_model),
    ]
    lines = ["### HARDWARE PROFILE (detected or configured; unknown details are omitted)"]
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
    """Constructs a compact, structured prompt payload from telemetry, alerts, and optional trigger event."""
    cpu = metrics.get("cpu", {})
    ram = metrics.get("ram", {})
    disk = metrics.get("disk", {})
    gpu = metrics.get("gpu", {})

    prompt_lines = []

    if trigger_reason:
        prompt_lines.append("### 🚨 TRIGGERING CRITICAL ANOMALY EVENT")
        prompt_lines.append(f"CRITICAL BREACH: {trigger_reason}")
        prompt_lines.append("IMMEDIATE ACTION REQUIRED: Prioritize diagnosing the root cause of this specific anomaly.")
        prompt_lines.append("")

    prompt_lines.extend([
        "### CURRENT SYSTEM TELEMETRY SNAPSHOT",
        f"- CPU Usage: {cpu.get('usage', 0.0):.1f}% | Clock: {cpu.get('frequency', 0.0):.0f} MHz",
        f"- CPU Temp: {cpu.get('temperature', 0.0):.1f}°C | Power: {cpu.get('power_watts', 0.0):.1f} W",
        f"- Memory (RAM): {ram.get('percent', 0.0):.1f}% used ({ram.get('used', 0) / (1024**3):.1f} / {ram.get('total', 0) / (1024**3):.1f} GB)",
        f"- Disk: {disk.get('percent', 0.0):.1f}% capacity ({disk.get('mount', '/')})",
    ])
    prompt_lines.extend(hardware_profile_lines(metrics))

    if gpu.get("available"):
        prompt_lines.append(
            f"- GPU: {gpu.get('name', 'NVIDIA GPU')} | Usage: {gpu.get('usage', 0.0):.0f}% | Temp: {gpu.get('temperature', 0.0):.0f}°C | Clock: {gpu.get('clock_mhz', 0)} MHz"
        )
        prompt_lines.append(
            f"- VRAM: {gpu.get('vram_used', 0) / (1024**3):.1f} / {gpu.get('vram_total', 0) / (1024**3):.1f} GB | Board Power: {gpu.get('power_watts', 0.0):.0f} W"
        )
    else:
        prompt_lines.append("- GPU: Sensor telemetry unavailable or inactive.")

    if health_score:
        prompt_lines.append(
            f"- Composite PC Health Score: {health_score.get('total_score', 0)}/100 ({health_score.get('status', 'Unknown')})"
        )
        prompt_lines.append(
            f"  (Thermal: {health_score.get('thermal_score', 0)}%, Memory/Storage: {health_score.get('memory_storage_score', 0)}%, Headroom: {health_score.get('headroom_score', 0)}%)"
        )

    if alerts:
        prompt_lines.append("\n### RECENT ALERTS & ANOMALIES (Trailing Window)")
        for a in alerts[:5]:
            ts = a.get("timestamp", "")
            sev = a.get("severity", "info").upper()
            msg = a.get("message", "")
            prompt_lines.append(f"- [{sev}] {ts}: {msg}")
    else:
        prompt_lines.append("\n### RECENT ALERTS: None. All other monitored sensors within baseline bounds.")

    prompt_lines.append("\nProvide concise diagnostic evaluation now:")
    return "\n".join(prompt_lines)
