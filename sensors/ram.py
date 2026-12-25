"""
sensors/ram.py - System memory telemetry.
Degrades gracefully when psutil is unavailable.
"""

import math

try:
    import psutil
except ImportError:
    psutil = None


def _unavailable_ram() -> dict:
    return {
        "total": 0,
        "used": 0,
        "free": 0,
        "available_bytes": 0,
        "percent": 0.0,
        "available": False,
    }


def get_ram_info():
    if psutil is None:
        return _unavailable_ram()
    try:
        mem = psutil.virtual_memory()
        percent = float(mem.percent)
        if not math.isfinite(percent):
            return _unavailable_ram()
    except Exception:
        return _unavailable_ram()
    return {
        "total": mem.total,
        "used": mem.used,
        "free": mem.available,
        "available_bytes": mem.available,
        "percent": percent,
        "available": True,
    }
