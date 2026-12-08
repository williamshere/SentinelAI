"""Low-frequency Windows storage reliability telemetry.

The query is cached per drive because spawning PowerShell repeatedly is expensive.
When Windows does not expose SMART data, the result explicitly identifies itself as
an unavailable baseline instead of pretending it is a measured value.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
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


def get_storage_health(drive_letter: str = "C:", force_refresh: bool = False) -> dict[str, Any]:
    """Return cached Windows reliability data without creating a visible shell."""
    letter = _normalize_drive_letter(drive_letter)
    if letter is None:
        return _fallback("invalid_drive")

    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(letter)
        if entry is not None and not force_refresh:
            cached_at, cached_result = entry
            ttl = CACHE_TTL_SECONDS if cached_result.get("available") else FAILURE_CACHE_TTL_SECONDS
            if (now - cached_at) < ttl:
                return dict(cached_result)

    if os.name != "nt":
        result_data = _fallback("unsupported_platform")
        with _cache_lock:
            _cache[letter] = (time.monotonic(), result_data)
        return dict(result_data)

    command = (
        "$ErrorActionPreference='Stop'; "
        f"$p=Get-Partition -DriveLetter '{letter}'; "
        "$d=Get-Disk -Number $p.DiskNumber; "
        "$pd=Get-PhysicalDisk | Where-Object {$_.DeviceId -eq $d.Number} | Select-Object -First 1; "
        "$r=Get-StorageReliabilityCounter -PhysicalDisk $pd; "
        "$us=if ($r.PSObject.Properties['UnsafeShutdowns']) { $r.UnsafeShutdowns } else { $null }; "
        "[pscustomobject]@{Model=$pd.FriendlyName;MediaType=$pd.MediaType;Wear=$r.Wear;Temperature=$r.Temperature;PowerOnHours=$r.PowerOnHours;UnsafeShutdowns=$us;ReadErrors=$r.ReadErrorsTotal;WriteErrors=$r.WriteErrorsTotal}|ConvertTo-Json -Compress"
    )
    try:
        run_kwargs = {"capture_output": True, "text": True, "timeout": 5.0}
        startupinfo_cls = getattr(subprocess, "STARTUPINFO", None)
        if startupinfo_cls is not None:
            startupinfo = startupinfo_cls()
            startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
            startupinfo.wShowWindow = 0
            run_kwargs["startupinfo"] = startupinfo
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", None)
        if creationflags is not None:
            run_kwargs["creationflags"] = creationflags
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            **run_kwargs,
        )
        raw = json.loads(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else {}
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
                "health_percent": round(max(0.0, 100.0 - wear), 1) if wear is not None else None,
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
