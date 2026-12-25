"""
sensors/cpu.py - CPU utilization, frequency, temperature, and wattage telemetry module.
Hardened against COM threading leaks, crashes during extended runtimes, and includes
calibrated standard-user thermal estimation when WMI elevation is restricted.
"""

import math
import os
import threading
import time

try:
    from config import WMI_SENSOR_INTERVAL_SECONDS
except ImportError:
    WMI_SENSOR_INTERVAL_SECONDS = 15.0

_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106

_fast_poll = False
_wmi_lock = threading.Lock()
_last_wmi_retry: float | None = None
_wmi_available: bool | None = None
_wmi_sensor_cache: dict = {
    "timestamp": None,
    "temperature": 0.0,
    "power_watts": 0.0,
    "source": "unavailable",
}


def set_fast_poll(enabled: bool):
    global _fast_poll
    with _wmi_lock:
        _fast_poll = bool(enabled)


try:
    import psutil
except ImportError:
    psutil = None


def is_admin() -> bool:
    """Check if current process has administrative / elevated privileges."""
    if os.name == "nt":
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    else:
        try:
            return os.geteuid() == 0
        except Exception:
            return False


def _query_wmi_hardware_sensors(wmi_module) -> tuple[float, float, str] | None:
    (
        "Enumerate LHM/OHM WMI namespaces inside an inner scope so COM proxies release "
        "before CoUninitialize."
    )
    for namespace, source in (
        ("root\\LibreHardwareMonitor", "wmi_lhm"),
        ("root\\OpenHardwareMonitor", "wmi_ohm"),
    ):
        try:
            sensors = wmi_module.WMI(namespace=namespace).Sensor()
        except Exception:
            continue

        package_temps: list[float] = []
        other_cpu_temps: list[float] = []
        package_powers: list[float] = []
        other_cpu_powers: list[float] = []

        for sensor in sensors:
            sensor_type = str(getattr(sensor, "SensorType", "")).lower()
            name = str(getattr(sensor, "Name", "")).upper()
            raw_val = getattr(sensor, "Value", None)
            if raw_val is None:
                continue
            try:
                value = float(raw_val)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue

            if sensor_type == "temperature" and "CPU" in name and 0.0 < value < 130.0:
                if "PACKAGE" in name:
                    package_temps.append(value)
                else:
                    other_cpu_temps.append(value)
            elif (
                sensor_type == "power"
                and ("CPU PACKAGE" in name or "CPU POWER" in name)
                and 0.0 < value < 1000.0
            ):
                if "PACKAGE" in name:
                    package_powers.append(value)
                else:
                    other_cpu_powers.append(value)

        temp = (
            round(max(package_temps), 1)
            if package_temps
            else (round(max(other_cpu_temps), 1) if other_cpu_temps else 0.0)
        )
        power = (
            round(max(package_powers), 1)
            if package_powers
            else (round(max(other_cpu_powers), 1) if other_cpu_powers else 0.0)
        )
        if temp > 0.0 or power > 0.0:
            return temp, power, source

    return None


def _read_wmi_cpu_sensors() -> dict:
    """Read CPU temperature and power in one throttled, balanced WMI call.

    WMI enumeration is slow enough to cause visible stutter if it runs for every
    telemetry refresh. Pairing CoInitializeEx/CoUninitialize also prevents the
    per-thread COM reference leak that accumulated in the previous loop.
    """
    global _last_wmi_retry, _wmi_available, _wmi_sensor_cache

    with _wmi_lock:
        now = time.monotonic()
        interval = 1.0 if _fast_poll else WMI_SENSOR_INTERVAL_SECONDS
        last_ts = _wmi_sensor_cache.get("timestamp")
        if last_ts is not None and (now - last_ts) < interval:
            return dict(_wmi_sensor_cache)

        _wmi_sensor_cache = {
            "timestamp": now,
            "temperature": 0.0,
            "power_watts": 0.0,
            "source": "unavailable",
        }
        if os.name != "nt" or (
            _wmi_available is False
            and _last_wmi_retry is not None
            and (now - _last_wmi_retry) < 60.0
        ):
            return dict(_wmi_sensor_cache)

        # Libre/Open Hardware Monitor namespaces require elevation on typical
        # Windows installs. Avoid a costly failed COM/WMI round trip every minute
        # for a standard-user dashboard session.
        if not is_admin():
            _wmi_available = False
            _last_wmi_retry = now
            return dict(_wmi_sensor_cache)

        _last_wmi_retry = now
        pythoncom = None
        initialized_com = False
        try:
            import pythoncom as _pythoncom
            import wmi

            pythoncom = _pythoncom

            try:
                if hasattr(pythoncom, "CoInitializeEx"):
                    pythoncom.CoInitializeEx(0)
                else:
                    pythoncom.CoInitialize()
                initialized_com = True
            except Exception as com_exc:
                if getattr(com_exc, "hresult", None) != _RPC_E_CHANGED_MODE:
                    raise
                initialized_com = False

            reading = _query_wmi_hardware_sensors(wmi)
            if reading is not None:
                temp, power, source = reading
                _wmi_sensor_cache["temperature"] = temp
                _wmi_sensor_cache["power_watts"] = power
                _wmi_sensor_cache["source"] = source
                _wmi_available = True
            else:
                _wmi_available = False
        except Exception:
            _wmi_available = False
        finally:
            if initialized_com and pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
        return dict(_wmi_sensor_cache)


def _estimate_cpu_temperature(power_watts: float) -> float:
    (
        "\n    Calibrated thermal model for Intel Core i7-12700 cooled by a 360mm AIO "
        "liquid cooler.\n\n    Physics Baseline:\n    - T_ambient: 24.0 C typical "
        "indoor ambient\n    - Cooler Master MasterLiquid 360 nominal thermal "
        "resistance (theta): 0.21 C/W\n    - Dynamic die-to-integrated heat spreader "
        "gradient: (watts / 160.0) * 12.0 C\n"
    )
    try:
        watts = float(power_watts or 0.0)
    except (TypeError, ValueError):
        watts = 0.0
    if not math.isfinite(watts):
        watts = 0.0
    watts = max(0.0, min(240.0, watts))
    estimated = 24.0 + (0.21 * watts) + ((watts / 160.0) * 12.0)
    return round(max(20.0, min(100.0, estimated)), 1)


def _get_cpu_temperature(
    allow_fallback: bool = False,
    power_watts: float = 0.0,
    wmi_values: dict | None = None,
) -> tuple[float, str, str | None]:
    """
    Retrieve CPU package or core temperature in Celsius with cross-platform fallbacks.
    Returns: (temperature_celsius, sensor_source, error_detail)
    """
    # 1. psutil hardware sensor temperatures
    if psutil is not None:
        try:
            if hasattr(psutil, "sensors_temperatures"):
                temps = psutil.sensors_temperatures()
                if temps:
                    recognized = (
                        "coretemp",
                        "k10temp",
                        "cpu_thermal",
                        "cpu-thermal",
                        "soc_thermal",
                    )
                    candidates = []
                    for name, entries in temps.items():
                        if name in recognized or "cpu" in name.lower():
                            for entry in entries:
                                if entry.current is None:
                                    continue
                                val = float(entry.current)
                                if math.isfinite(val) and 0.0 < val < 130.0:
                                    candidates.append((val, name))
                    if candidates:
                        val, name = max(candidates)
                        return round(val, 1), f"psutil_{name}", None
        except Exception:
            pass

    # 2. Throttled Windows WMI fallback (shared with power telemetry).
    wmi_data = wmi_values if wmi_values is not None else _read_wmi_cpu_sensors()
    wmi_temp = wmi_data.get("temperature", 0.0)
    if (
        isinstance(wmi_temp, (int, float))
        and math.isfinite(wmi_temp)
        and wmi_temp > 0.0
    ):
        return float(wmi_temp), wmi_data.get("source", "wmi"), None

    # 3. Standard-user calibrated fallback if explicitly requested
    if allow_fallback and math.isfinite(power_watts) and power_watts > 0.0:
        estimated_temp = _estimate_cpu_temperature(power_watts)
        return (
            estimated_temp,
            "estimated_thermal_model",
            (
                "Administrator privileges recommended for direct WMI hardware "
                "registers; displaying calibrated 360mm AIO thermal estimate."
            ),
        )

    if os.name == "nt" and not is_admin():
        return (
            0.0,
            "unavailable",
            (
                "Administrator privileges required to access "
                "LibreHardwareMonitor WMI temperature sensors on Windows."
            ),
        )

    return (
        0.0,
        "unavailable",
        "No hardware temperature sensors reported by OS drivers or WMI.",
    )


def _get_cpu_power_watts(
    usage_percent: float, wmi_values: dict | None = None
) -> tuple[float, str]:
    """
    Retrieve CPU package power in Watts via WMI or dynamic utilization TDP curve.
    Returns: (power_watts, power_source)
    """
    wmi_data = wmi_values if wmi_values is not None else _read_wmi_cpu_sensors()
    wmi_power = wmi_data.get("power_watts", 0.0)
    if (
        isinstance(wmi_power, (int, float))
        and math.isfinite(wmi_power)
        and wmi_power > 0.0
    ):
        return float(wmi_power), f"{wmi_data.get('source', 'wmi')}_power"

    # Dynamic TDP curve for Intel Core i7-12700 (15W idle up to ~160W full PL2)
    try:
        pct = float(usage_percent or 0.0)
        if not math.isfinite(pct):
            pct = 0.0
        pct = max(0.0, min(100.0, pct))
        estimated_watts = round(15.0 + (pct / 100.0) ** 1.35 * 145.0, 1)
        return estimated_watts, "estimated_tdp_curve"
    except Exception:
        return 0.0, "unavailable"


def get_cpu_info(allow_fallback: bool = True) -> dict:
    """Fetch unified CPU usage, frequency, temperature, and wattage consumption."""
    usage = 0.0
    frequency = 0.0
    if psutil is not None:
        try:
            raw_usage = float(psutil.cpu_percent(interval=None))
            usage = raw_usage if math.isfinite(raw_usage) else 0.0
        except Exception:
            usage = 0.0

        try:
            freq = psutil.cpu_freq()
            raw_freq = float(freq.current if freq and freq.current is not None else 0.0)
            frequency = raw_freq if math.isfinite(raw_freq) else 0.0
        except Exception:
            frequency = 0.0

    wmi_values = _read_wmi_cpu_sensors()
    power_watts, power_source = _get_cpu_power_watts(usage, wmi_values=wmi_values)
    raw_temp, temp_source, temp_error = _get_cpu_temperature(wmi_values=wmi_values)

    if raw_temp > 0.0:
        temperature = raw_temp
        is_estimated = False
        hardware_available = True
    elif allow_fallback:
        temperature = _estimate_cpu_temperature(power_watts)
        temp_source = "estimated_thermal_model"
        is_estimated = True
        hardware_available = False
        temp_error = (
            "Administrator privileges recommended for direct WMI hardware "
            "registers; displaying calibrated 360mm AIO thermal estimate."
        )
    else:
        temperature = 0.0
        is_estimated = False
        hardware_available = False

    return {
        "usage": usage,
        "frequency": frequency,
        "temperature": temperature,
        "power_watts": power_watts,
        "temp_source": temp_source,
        "power_source": power_source,
        "temp_error": temp_error,
        "is_elevated": is_admin(),
        "is_estimated_temp": is_estimated,
        "temp_available": hardware_available,
        "available": psutil is not None,
    }

