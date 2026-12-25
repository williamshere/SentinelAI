"""
ai/health.py - Weighted PC Health Score formula implementation.
Formula: 40% Thermal + 30% Memory/Storage + 30% Hardware Headroom.
"""

from .llm import optional_float, safe_float


def _weighted_combine(items: list[tuple[float, float | None]]) -> float | None:
    """Combine available (weight, score) pairs, re-normalizing weights."""
    available = [(w, s) for w, s in items if s is not None]
    if not available:
        return None
    total_weight = sum(w for w, _ in available)
    return sum(w * s for w, s in available) / total_weight


def _calc_ram_score(ram_pct: float) -> float:
    """Continuous piecewise-linear RAM health score (0-100)."""
    pct = max(0.0, min(100.0, ram_pct))
    if pct <= 60.0:
        return 100.0 - (pct * 0.8)
    return max(0.0, 52.0 - (pct - 60.0) * 1.3)


def _calc_disk_score(disk_pct: float) -> float:
    """Continuous piecewise-linear Disk health score (0-100)."""
    pct = max(0.0, min(100.0, disk_pct))
    if pct <= 75.0:
        return 100.0 - (pct * 0.7)
    return max(0.0, 47.5 - (pct - 75.0) * 1.9)


def _calc_gpu_thermal_score(temp: float) -> float:
    """Calculate a generic GPU thermal health score (0-100)."""
    if temp <= 0:
        return 100.0
    if temp <= 65.0:
        return 100.0
    elif temp <= 75.0:
        # Scale 100 -> 80
        return 100.0 - ((temp - 65.0) / 10.0) * 20.0
    elif temp <= 85.0:
        # Scale 80 -> 40
        return 80.0 - ((temp - 75.0) / 10.0) * 40.0
    else:
        # Critical throttle zone: Scale 40 -> 0 at 95C+
        return max(0.0, 40.0 - ((temp - 85.0) / 10.0) * 40.0)


def _calc_cpu_thermal_score(temp: float) -> float:
    """Calculate a generic CPU thermal health score (0-100)."""
    if temp <= 0:
        return 100.0
    if temp <= 65.0:
        return 100.0
    elif temp <= 80.0:
        # Scale 100 -> 75
        return 100.0 - ((temp - 65.0) / 15.0) * 25.0
    elif temp <= 90.0:
        # Scale 75 -> 30
        return 75.0 - ((temp - 80.0) / 10.0) * 45.0
    else:
        # Scale 30 -> 0 at 100C+
        return max(0.0, 30.0 - ((temp - 90.0) / 10.0) * 30.0)


def calculate_health_score(metrics: dict) -> dict:
    """
    Computes a comprehensive, normalized 0-100 PC Health Score.
    Weighted Breakdown:
      - 40% Thermal (GPU & CPU Temperatures)
      - 30% Memory & Storage (RAM & Disk availability)
      - 30% Hardware Headroom (CPU & GPU VRAM compute reserve)
    """
    cpu = metrics.get("cpu") or {}
    ram = metrics.get("ram") or {}
    disk = metrics.get("disk") or {}
    gpu = metrics.get("gpu") or {}

    # 1. Thermal Sub-Score (40% Weight)
    cpu_temp = safe_float(cpu.get("temperature"))
    if cpu.get("is_estimated_temp") or cpu.get("temp_available") is False:
        cpu_temp = 0.0
    gpu_temp = safe_float(gpu.get("temperature")) if gpu.get("available") else 0.0

    gpu_thermal = _calc_gpu_thermal_score(gpu_temp) if gpu_temp > 0 else None
    cpu_thermal = _calc_cpu_thermal_score(cpu_temp) if cpu_temp > 0 else None
    thermal_score = _weighted_combine([(0.5, gpu_thermal), (0.5, cpu_thermal)])

    # 2. Memory & Storage Sub-Score (30% Weight)
    ram_pct_opt = optional_float(ram.get("percent"))
    disk_pct_opt = optional_float(disk.get("percent"))
    ram_pct = max(0.0, min(100.0, ram_pct_opt)) if ram_pct_opt is not None else 0.0
    disk_pct = max(0.0, min(100.0, disk_pct_opt)) if disk_pct_opt is not None else 0.0

    ram_score = _calc_ram_score(ram_pct) if ram_pct_opt is not None else None
    disk_score = _calc_disk_score(disk_pct) if disk_pct_opt is not None else None
    memory_storage_score = _weighted_combine([(0.60, ram_score), (0.40, disk_score)])
    if memory_storage_score is not None:
        memory_storage_score = min(100.0, max(0.0, memory_storage_score))

    # 3. Hardware Headroom Sub-Score (30% Weight)
    cpu_usage_opt = optional_float(cpu.get("usage"))
    cpu_usage = (
        max(0.0, min(100.0, cpu_usage_opt)) if cpu_usage_opt is not None else 0.0
    )
    cpu_headroom = max(0.0, 100.0 - cpu_usage) if cpu_usage_opt is not None else None

    vram_total = safe_float(gpu.get("vram_total"))
    vram_used = max(0.0, safe_float(gpu.get("vram_used")))
    if gpu.get("available") and vram_total > 0:
        vram_pct = max(0.0, min(100.0, (vram_used / vram_total) * 100.0))
        vram_headroom = max(0.0, 100.0 - vram_pct)
    else:
        vram_headroom = None
    headroom_score = _weighted_combine([(0.50, cpu_headroom), (0.50, vram_headroom)])

    # Composite Weighted Health Score (re-normalized across available sub-scores)
    raw_total = _weighted_combine(
        [
            (0.40, thermal_score),
            (0.30, memory_storage_score),
            (0.30, headroom_score),
        ]
    )
    if raw_total is None:
        raw_total = 0.0
    total_score = int(round(max(0.0, min(100.0, raw_total))))

    # Status and Palette Mapping
    if total_score >= 90:
        status = "Optimal"
        color = "#34d399"  # Emerald green
    elif total_score >= 75:
        status = "Normal"
        color = "#38bdf8"  # Cyan
    elif total_score >= 60:
        status = "Warning"
        color = "#f59e0b"  # Amber
    else:
        status = "Critical"
        color = "#ef4444"  # Rose red

    return {
        "total_score": total_score,
        "status": status,
        "color": color,
        "thermal_complete": bool(
            cpu_temp > 0 and (not gpu.get("available") or gpu_temp > 0)
        ),
        "thermal_score": round(thermal_score, 1) if thermal_score is not None else None,
        "memory_storage_score": round(memory_storage_score, 1)
        if memory_storage_score is not None
        else None,
        "headroom_score": round(headroom_score, 1)
        if headroom_score is not None
        else None,
        "breakdown": {
            "cpu_temp": cpu_temp,
            "gpu_temp": gpu_temp,
            "ram_pct": ram_pct,
            "disk_pct": disk_pct,
            "cpu_usage": cpu_usage,
        },
    }
