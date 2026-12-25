from unittest.mock import patch

import pytest

import sensors.storage_health as storage_health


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
    with (
        patch.object(storage_health.os, "name", "nt"),
        patch.object(
            storage_health,
            "_query_windows_storage",
            return_value={"Model": "Example drive"},
        ),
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
    payload_c = {
        "Model": "NVMe C",
        "MediaType": 4,
        "Wear": "NaN",
        "Temperature": "NaN",
        "PowerOnHours": 1200,
        "UnsafeShutdowns": 3,
        "ReadErrors": 0,
        "WriteErrors": 0,
    }
    payload_d = {
        "Model": "Archive D",
        "MediaType": 3,
        "Wear": 12.0,
        "Temperature": 34.0,
    }

    with (
        patch.object(storage_health.os, "name", "nt"),
        patch.object(
            storage_health,
            "_query_windows_storage",
            side_effect=[payload_c, payload_d],
        ) as mock_query,
    ):
        res_c = storage_health.get_storage_health("c:\\")
        res_c_cached = storage_health.get_storage_health("C:")
        res_d = storage_health.get_storage_health("D:")

    assert mock_query.call_count == 2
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
        patch.object(
            storage_health,
            "_query_windows_storage",
            side_effect=[
                TimeoutError(),
                {"Model": "Recovered SSD", "MediaType": 0, "Wear": 5},
            ],
        ),
        patch.object(
            storage_health.time,
            "monotonic",
            side_effect=[100.0, 100.0, 110.0, 135.0, 135.0],
        ),
    ):
        failed = storage_health.get_storage_health("C:")
        cached_fail = storage_health.get_storage_health("C:")
        recovered = storage_health.get_storage_health("C:")

    assert failed["available"] is False
    assert cached_fail["available"] is False
    assert recovered["available"] is True
    assert recovered["media_type"] == "Unknown"
    assert recovered["health_percent"] == 95.0


def test_query_windows_storage_uses_cim_bindings(monkeypatch):
    class Counter:
        Wear = 7
        Temperature = 38
        PowerOnHours = 420
        UnsafeShutdowns = 2
        ReadErrorsTotal = 0
        WriteErrorsTotal = 1

    class PhysicalDisk:
        FriendlyName = "Python SSD"
        MediaType = 4

        def associators(self, **kwargs):
            assert (
                kwargs["wmi_association_class"]
                == "MSFT_PhysicalDiskToStorageReliabilityCounter"
            )
            return [Counter()]

    class Storage:
        def MSFT_Partition(self, DriveLetter):
            assert DriveLetter == "C"
            return [type("Partition", (), {"DiskNumber": 3})()]

        def MSFT_PhysicalDisk(self, DeviceId):
            assert DeviceId == "3"
            return [PhysicalDisk()]

    class WmiModule:
        @staticmethod
        def WMI(**kwargs):
            assert kwargs == {"namespace": r"root\Microsoft\Windows\Storage"}
            return Storage()

    class PythoncomModule:
        initialized = False
        uninitialized = False

        @classmethod
        def CoInitialize(cls):
            cls.initialized = True

        @classmethod
        def CoUninitialize(cls):
            cls.uninitialized = True

    monkeypatch.setitem(__import__("sys").modules, "wmi", WmiModule)
    monkeypatch.setitem(__import__("sys").modules, "pythoncom", PythoncomModule)

    result = storage_health._query_windows_storage("C")

    assert result == {
        "Model": "Python SSD",
        "MediaType": 4,
        "Wear": 7,
        "Temperature": 38,
        "PowerOnHours": 420,
        "UnsafeShutdowns": 2,
        "ReadErrors": 0,
        "WriteErrors": 1,
    }
    assert PythoncomModule.initialized is True
    assert PythoncomModule.uninitialized is True
