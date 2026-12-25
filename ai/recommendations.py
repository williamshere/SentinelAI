(
    "\nai/recommendations.py - Deterministic rule-based hardware advice and "
    "recommendation synthesizer.\n"
)

from .llm import safe_float


def get_deterministic_recommendations(
    metrics: dict, health_score: dict | None = None
) -> list[str]:
    """
    Evaluates raw metrics against general desktop thresholds and produces
    hardware-agnostic technical recommendations.
    """
    recs = []
    cpu = metrics.get("cpu") or {}
    ram = metrics.get("ram") or {}
    disk = metrics.get("disk") or {}
    gpu = metrics.get("gpu") or {}

    cpu_usage = safe_float(cpu.get("usage"))
    cpu_temp = safe_float(cpu.get("temperature"))
    cpu_temp_measured = (
        not cpu.get("is_estimated_temp") and cpu.get("temp_available") is not False
    )
    ram_pct = safe_float(ram.get("percent"))
    disk_pct = safe_float(disk.get("percent"))

    # 1. Thermal checks (only act on measured CPU temperature sensors)
    if cpu_temp_measured:
        if cpu_temp >= 85.0:
            recs.append(
                (
                    "CPU temperature is high (>=85°C): Check the processor's "
                    "thermal limits, cooler operation, and airflow."
                )
            )
        elif cpu_temp >= 75.0:
            recs.append(
                (
                    "CPU temperature is elevated (>=75°C): Check the "
                    "cooler and case airflow under sustained load."
                )
            )

    if gpu.get("available"):
        gpu_temp = safe_float(gpu.get("temperature"))
        gpu_usage = safe_float(gpu.get("usage"))
        vram_used = max(0.0, safe_float(gpu.get("vram_used")))
        vram_total = safe_float(gpu.get("vram_total"))
        vram_pct = (vram_used / vram_total) * 100.0 if vram_total > 0 else None

        if gpu_temp >= 82.0:
            recs.append(
                (
                    "GPU core temperature is elevated (>=82°C): Check the "
                    "GPU's manufacturer limits, fan operation, and case airflow."
                )
            )
        if vram_pct is not None and vram_pct >= 90.0:
            recs.append(
                (
                    f"GPU memory is near capacity ({vram_pct:.1f}%): "
                    f"Reduce graphics or compute workload memory use."
                )
            )
        elif gpu_usage >= 95.0 and cpu_usage <= 20.0:
            recs.append(
                (
                    "GPU bound workload detected: System has significant CPU "
                    "compute headroom for background logging and analytics."
                )
            )

    # 2. Memory & Disk checks
    if ram_pct >= 85.0:
        recs.append(
            (
                f"System memory heavily utilized ({ram_pct:.1f}%): Audit "
                f"background development servers and container memory limits."
            )
        )

    if disk_pct >= 88.0:
        recs.append(
            (
                f"System drive capacity low ({disk_pct:.1f}% used): Prune "
                f"package caches, old build artifacts, and temp files."
            )
        )

    # 3. Baseline recommendation if everything is nominal
    if not recs:
        recs.append(
            (
                "System operating within optimal parameters. "
                "All thermal and hardware headrooms are healthy."
            )
        )

    return recs

