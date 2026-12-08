import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import sensors.storage_health as storage_health


class FakeStartupInfo:
    dwFlags = 0
    wShowWindow = 0


@pytest.fixture(autouse=True)
def reset_storage_health_cache():
    storage_health._cache.clear()
    yield
    storage_health._cache.clear()


def test_unavailable_storage_fallback_keeps_health_unknown():
    result = storage_health._fallback()

    assert result["available"] is False
    assert result["health_percent"] is None
    assert result["wear_percent"] is None
    assert result["tbw_terabytes"] is None
    assert result["read_errors"] is None


def test_missing_wear_field_does_not_become_zero_wear():
    completed = SimpleNamespace(returncode=0, stdout='{"Model":"Example drive"}')
    with (
        patch.object(storage_health.os, "name", "nt"),
        patch.object(storage_health.subprocess, "STARTUPINFO", FakeStartupInfo, create=True),
        patch.object(storage_health.subprocess, "STARTF_USESHOWWINDOW", 1, create=True),
        patch.object(storage_health.subprocess, "run", return_value=completed),
    ):
        result = storage_health.get_storage_health(force_refresh=True)

    assert result["available"] is True
    assert result["wear_percent"] is None
    assert result["health_percent"] is None
    assert result["media_type"] == "Unknown"


def test_invalid_drive_letter_returns_graceful_fallback_without_caching():
    for bad_drive in (None, 123, "", "C:\\bad", "1:", "é:"):
        result = storage_health.get_storage_health(bad_drive)
        assert result["available"] is False
        assert result["source"] == "invalid_drive"
    assert storage_health._cache == {}


def test_storage_health_per_drive_cache_media_type_and_nan_filtering():
    payload_c = json.dumps({
        "Model": "NVMe C",
        "MediaType": 4,
        "Wear": "NaN",
        "Temperature": float("inf") if False else "NaN",
        "PowerOnHours": 1200,
        "UnsafeShutdowns": 3,
        "ReadErrors": 0,
        "WriteErrors": 0,
    })
    payload_d = json.dumps({
        "Model": "Archive D",
        "MediaType": 3,
        "Wear": 12.0,
        "Temperature": 34.0,
    })

    with (
        patch.object(storage_health.os, "name", "nt"),
        patch.object(storage_health.subprocess, "STARTUPINFO", FakeStartupInfo, create=True),
        patch.object(storage_health.subprocess, "STARTF_USESHOWWINDOW", 1, create=True),
        patch.object(
            storage_health.subprocess,
            "run",
            side_effect=[
                SimpleNamespace(returncode=0, stdout=payload_c),
                SimpleNamespace(returncode=0, stdout=payload_d),
            ],
        ) as mock_run,
    ):
        res_c = storage_health.get_storage_health("c:\\")
        res_c_cached = storage_health.get_storage_health("C:")
        res_d = storage_health.get_storage_health("D:")

    assert mock_run.call_count == 2
    assert res_c == res_c_cached
    assert res_c["media_type"] == "SSD"
    assert res_c["wear_percent"] is None
    assert res_c["temperature_c"] is None
    assert res_c["power_on_hours"] == 1200
    assert res_c["unsafe_shutdowns"] == 3
    assert res_d["media_type"] == "HDD"
    assert res_d["health_percent"] == 88.0


def test_storage_health_timeout_uses_short_retry_ttl():
    with (
        patch.object(storage_health.os, "name", "nt"),
        patch.object(storage_health.subprocess, "STARTUPINFO", FakeStartupInfo, create=True),
        patch.object(storage_health.subprocess, "STARTF_USESHOWWINDOW", 1, create=True),
        patch.object(
            storage_health.subprocess,
            "run",
            side_effect=[
                subprocess.TimeoutExpired(cmd="powershell", timeout=5.0),
                SimpleNamespace(returncode=0, stdout='{"Model":"Recovered SSD","MediaType":0,"Wear":5}'),
            ],
        ),
        patch.object(storage_health.time, "monotonic", side_effect=[100.0, 100.0, 110.0, 135.0, 135.0]),
    ):
        failed = storage_health.get_storage_health("C:")
        cached_fail = storage_health.get_storage_health("C:")
        recovered = storage_health.get_storage_health("C:")

    assert failed["available"] is False
    assert cached_fail["available"] is False
    assert recovered["available"] is True
    assert recovered["media_type"] == "Unknown"
    assert recovered["health_percent"] == 95.0
