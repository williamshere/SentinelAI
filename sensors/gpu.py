(
    "\nsensors/gpu.py - NVIDIA GPU monitoring module via pynvml with "
    "fallback.\nHardened against handle leaks, mid-session NVML resets, and crashes "
    "during extended runtimes.\n"
)

import atexit
import math
import threading
import time
import warnings

warnings.filterwarnings("ignore", category=FutureWarning, message=".*pynvml.*")

_NVML_RETRY_INTERVAL = 5.0
_FALLBACK_RETRY_INTERVAL = 5.0

_gpu_lock = threading.RLock()
_nvml_initialized: bool = False
_nvml_available: bool = False
_nvml_handle = None
_nvml_retry_at: float = 0.0
_fallback_retry_at: float = 0.0
_fallback_cache: dict | None = None


def _safe_int(value, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
        return int(num) if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _safe_float(value, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _reset_nvml_locked() -> None:
    """Shut down NVML if initialized and clear cached handle state."""
    global _nvml_initialized, _nvml_available, _nvml_handle
    if _nvml_initialized:
        try:
            import pynvml

            pynvml.nvmlShutdown()
        except Exception:
            pass
    _nvml_initialized = False
    _nvml_available = False
    _nvml_handle = None


def shutdown_gpu() -> None:
    """Cleanly release NVML resources on process exit or manual teardown."""
    global _nvml_retry_at
    with _gpu_lock:
        _reset_nvml_locked()
        _nvml_retry_at = 0.0


atexit.register(shutdown_gpu)


def _ensure_nvml() -> bool:
    global _nvml_initialized, _nvml_available, _nvml_handle, _nvml_retry_at
    with _gpu_lock:
        if _nvml_initialized:
            return _nvml_available

        now = time.monotonic()
        if now < _nvml_retry_at:
            return False

        try:
            import pynvml

            pynvml.nvmlInit()
            _nvml_initialized = True
            count = pynvml.nvmlDeviceGetCount()
            if count > 0:
                _nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                _nvml_available = True
                _nvml_retry_at = 0.0
            else:
                _reset_nvml_locked()
                _nvml_retry_at = now + _NVML_RETRY_INTERVAL
        except Exception:
            _reset_nvml_locked()
            _nvml_retry_at = now + _NVML_RETRY_INTERVAL

        return _nvml_available


def get_gpu_info() -> dict:
    """Retrieve GPU utilization, memory, temperature, and power metrics safely."""
    global _fallback_retry_at, _fallback_cache

    with _gpu_lock:
        # 1. Attempt pynvml with persistent handle
        if _ensure_nvml() and _nvml_handle is not None:
            try:
                import pynvml

                name = pynvml.nvmlDeviceGetName(_nvml_handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")

                utilization = pynvml.nvmlDeviceGetUtilizationRates(_nvml_handle)
                memory_info = pynvml.nvmlDeviceGetMemoryInfo(_nvml_handle)
                temperature = pynvml.nvmlDeviceGetTemperature(
                    _nvml_handle, pynvml.NVML_TEMPERATURE_GPU
                )

                try:
                    power_mw = pynvml.nvmlDeviceGetPowerUsage(_nvml_handle)
                    power_watts = round(_safe_float(power_mw) / 1000.0, 1)
                except Exception:
                    power_watts = 0.0

                try:
                    graphics_clock = _safe_int(
                        pynvml.nvmlDeviceGetClockInfo(
                            _nvml_handle, pynvml.NVML_CLOCK_GRAPHICS
                        )
                    )
                except Exception:
                    graphics_clock = 0

                return {
                    "name": str(name or "NVIDIA GPU"),
                    "usage": _safe_float(getattr(utilization, "gpu", 0.0)),
                    "temperature": _safe_float(temperature),
                    "vram_used": _safe_int(getattr(memory_info, "used", 0)),
                    "vram_total": _safe_int(getattr(memory_info, "total", 0)),
                    "power_watts": power_watts,
                    "clock_mhz": graphics_clock,
                    "available": True,
                    "source": "pynvml",
                    "sampled_monotonic": time.monotonic(),
                    "is_cached": False,
                }
            except Exception:
                # Reset NVML state on mid-session errors/GPU resets so future calls can
                # recover
                _reset_nvml_locked()

        # Throttle missing-driver probes; unavailable hardware should cost little.
        now = time.monotonic()
        if now < _fallback_retry_at and _fallback_cache is not None:
            cached = dict(_fallback_cache)
            cached["is_cached"] = True
            return cached
        _fallback_retry_at = now + _FALLBACK_RETRY_INTERVAL

        # 2. Fallback to gpustat
        try:
            import gpustat

            gpus = gpustat.GPUStatCollection.new_query().jsonify().get("gpus", [])
            gpu = gpus[0]
            vram_used_bytes = _safe_int(gpu.get("memory.used")) * 1024 * 1024
            vram_total_bytes = _safe_int(gpu.get("memory.total")) * 1024 * 1024
            raw_usage = gpu.get("utilization.gpu")
            if raw_usage is None:
                raw_usage = gpu.get("usage")
            _fallback_cache = {
                "name": str(gpu.get("name") or "NVIDIA GPU"),
                "usage": _safe_float(raw_usage),
                "temperature": _safe_float(gpu.get("temperature.gpu")),
                "vram_used": vram_used_bytes,
                "vram_total": vram_total_bytes,
                "power_watts": 0.0,
                "clock_mhz": 0,
                "available": True,
                "source": "gpustat",
                "sampled_monotonic": time.monotonic(),
                "is_cached": False,
            }
            return dict(_fallback_cache)
        except Exception:
            pass

        # 3. Default fallback
        _fallback_cache = {
            "name": "GPU Sensor Unavailable",
            "usage": 0.0,
            "temperature": 0.0,
            "vram_used": 0,
            "vram_total": 0,
            "power_watts": 0.0,
            "clock_mhz": 0,
            "available": False,
            "source": "unavailable",
            "sampled_monotonic": time.monotonic(),
            "is_cached": False,
        }
        return dict(_fallback_cache)

