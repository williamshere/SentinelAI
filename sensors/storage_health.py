"""Low-frequency Windows storage reliability telemetry.

The query is cached per drive because CIM storage enumeration is relatively
expensive. When Windows does not expose SMART data, the result explicitly
identifies itself as unavailable instead of pretending it is a measured value.
"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any

CACHE_TTL_SECONDS = 300.0
FAILURE_CACHE_TTL_SECONDS = 30.0

_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, dict[str, Any]]] = {}

_MEDIA_TYPE_MAP: dict[Any, str] = {
    0: "Unknown",
    "0": "Unknown",
    "unspecified": "Unknown",
    "unknown": "Unknown",
    "": "Unknown",
    3: "HDD",
    "3": "HDD",
    "hdd": "HDD",
    4: "SSD",
    "4": "SSD",
    "ssd": "SSD",
    5: "SCM",
    "5": "SCM",
    "scm": "SCM",
}


def _fallback(source: str = "unavailable") -> dict[str, Any]:
    return {
        "model": "Storage SMART unavailable",
        "media_type": "Unknown",
        "health_percent": None,
        "wear_percent": None,
        "tbw_terabytes": None,
        "temperature_c": None,
        "power_on_hours": None,
        "unsafe_shutdowns": None,
        "read_errors": None,
        "write_errors": None,
        "available": False,
        "source": source,
    }


def _normalize_drive_letter(drive_letter: Any) -> str | None:
    if not isinstance(drive_letter, str):
        return None
    letter = drive_letter.strip().rstrip(":\\/").upper()
    if len(letter) != 1 or not letter.isascii() or not letter.isalpha():
        return None
    return letter


def _normalize_media_type(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "Unknown"
    if isinstance(value, int):
        return _MEDIA_TYPE_MAP.get(value, "Unknown")
    text = str(value).strip()
    mapped = _MEDIA_TYPE_MAP.get(text.lower())
    if mapped is not None:
        return mapped
    return text or "Unknown"


def _wmi_value(instance: Any, name: str, default: Any = None) -> Any:
    return getattr(instance, name, default)


def _query_windows_storage(letter: str) -> dict[str, Any]:
    """Query Windows Storage CIM classes without an external PowerShell process."""
    import pythoncom
    import wmi

    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        storage = wmi.WMI(namespace=r"root\Microsoft\Windows\Storage")

        partitions = storage.MSFT_Partition(DriveLetter=letter)
        if not partitions:
            return {}
        disk_number = _wmi_value(partitions[0], "DiskNumber")
        if disk_number is None:
            return {}

        physical_disks = storage.MSFT_PhysicalDisk(DeviceId=str(disk_number))
        if not physical_disks:
            return {}
        physical_disk = physical_disks[0]

        counters: list[Any] = []
        try:
            counters = list(
                physical_disk.associators(
                    wmi_association_class="MSFT_PhysicalDiskToStorageReliabilityCounter"
                )
            )
        except Exception:
            try:
                counters = list(
                    storage.MSFT_StorageReliabilityCounter(DeviceId=str(disk_number))
                )
            except Exception:
                counters = []

        if not counters:
            return {}
        counter = counters[0]
        return {
            "Model": _wmi_value(physical_disk, "FriendlyName"),
            "MediaType": _wmi_value(physical_disk, "MediaType"),
            "Wear": _wmi_value(counter, "Wear"),
            "Temperature": _wmi_value(counter, "Temperature"),
            "PowerOnHours": _wmi_value(counter, "PowerOnHours"),
            "UnsafeShutdowns": _wmi_value(counter, "UnsafeShutdowns"),
            "ReadErrors": _wmi_value(counter, "ReadErrorsTotal"),
            "WriteErrors": _wmi_value(counter, "WriteErrorsTotal"),
        }
    finally:
        if initialized:
            pythoncom.CoUninitialize()


def get_storage_health(
    drive_letter: str = "C:", force_refresh: bool = False
) -> dict[str, Any]:
    """Return cached Windows reliability data queried through Python WMI bindings."""
    letter = _normalize_drive_letter(drive_letter)
    if letter is None:
        return _fallback("invalid_drive")

    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(letter)
        if entry is not None and not force_refresh:
            cached_at, cached_result = entry
            ttl = (
                CACHE_TTL_SECONDS
                if cached_result.get("available")
                else FAILURE_CACHE_TTL_SECONDS
            )
            if (now - cached_at) < ttl:
                return dict(cached_result)

    if os.name != "nt":
        result_data = _fallback("unsupported_platform")
        with _cache_lock:
            _cache[letter] = (time.monotonic(), result_data)
        return dict(result_data)

    try:
        raw = _query_windows_storage(letter)
        if not isinstance(raw, dict) or not raw:
            result_data = _fallback("windows_storage_api_unavailable")
        else:

            def optional_number(key: str, cast=float):
                value = raw.get(key)
                if value is None or value == "" or isinstance(value, bool):
                    return None
                try:
                    num = float(value)
                except (TypeError, ValueError):
                    return None
                if not math.isfinite(num):
                    return None
                try:
                    return cast(num) if cast is int else cast(value)
                except (TypeError, ValueError):
                    return None

            wear = optional_number("Wear")
            result_data = {
                "model": str(raw.get("Model") or "Windows storage device"),
                "media_type": _normalize_media_type(raw.get("MediaType")),
                "health_percent": round(max(0.0, 100.0 - wear), 1)
                if wear is not None
                else None,
                "wear_percent": wear,
                "tbw_terabytes": None,
                "temperature_c": optional_number("Temperature"),
                "power_on_hours": optional_number("PowerOnHours", int),
                "unsafe_shutdowns": optional_number("UnsafeShutdowns", int),
                "read_errors": optional_number("ReadErrors", int),
                "write_errors": optional_number("WriteErrors", int),
                "available": True,
                "source": "windows_storage_api",
            }
    except Exception:
        result_data = _fallback("windows_storage_api_unavailable")

    with _cache_lock:
        _cache[letter] = (time.monotonic(), result_data)
    return dict(result_data)
