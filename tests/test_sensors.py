"""
tests/test_sensors.py - Unit tests for Sentinel AI telemetry sensor modules.
Validates CPU temperature and wattage metrics, dynamic TDP power curve,
calibrated thermal fallback model, elevation detection, GPU NVML/gpustat handling,
network delta clamping, RAM/disk degradation, and worker CLI argument validation.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import sensors  # noqa: E402
import sensors.cpu as cpu_module  # noqa: E402
import sensors.disk as disk_module  # noqa: E402
import sensors.gpu as gpu_module  # noqa: E402
import sensors.network as network_module  # noqa: E402
import sensors.ram as ram_module  # noqa: E402

from sensors.cpu import (  # noqa: E402
    _estimate_cpu_temperature,
    _get_cpu_power_watts,
    _get_cpu_temperature,
    get_cpu_info,
    is_admin,
)
from sensors.disk import get_disk_info, get_system_drive_mount  # noqa: E402
from sensors.gpu import get_gpu_info  # noqa: E402
from sensors.network import get_network_info  # noqa: E402
from sensors.ram import get_ram_info  # noqa: E402


class TestSensors(unittest.TestCase):
    def setUp(self):
        self._reset_sensor_globals()

    def tearDown(self):
        self._reset_sensor_globals()

    @staticmethod
    def _reset_sensor_globals():
        cpu_module._last_wmi_retry = None
        cpu_module._wmi_available = None
        cpu_module._wmi_sensor_cache = {
            "timestamp": None,
            "temperature": 0.0,
            "power_watts": 0.0,
            "source": "unavailable",
        }
        cpu_module._fast_poll = False

        gpu_module._nvml_initialized = False
        gpu_module._nvml_available = False
        gpu_module._nvml_handle = None
        gpu_module._nvml_retry_at = 0.0
        gpu_module._fallback_retry_at = 0.0
        gpu_module._fallback_cache = None

        network_module._last_net_io = None
        network_module._last_net_time = None

    def test_sensors_package_exports_process_info(self):
        self.assertIn("get_process_info", sensors.__all__)
        self.assertTrue(callable(sensors.get_process_info))

    def test_cpu_info_returns_expected_keys(self):
        info = get_cpu_info()
        expected_keys = {
            "usage",
            "frequency",
            "temperature",
            "power_watts",
            "temp_available",
            "temp_source",
            "power_source",
            "is_elevated",
            "is_estimated_temp",
            "available",
        }
        self.assertTrue(expected_keys.issubset(info.keys()))
        self.assertIsInstance(info["usage"], (int, float))
        self.assertIsInstance(info["frequency"], (int, float))
        self.assertIsInstance(info["temperature"], (int, float))
        self.assertIsInstance(info["power_watts"], (int, float))
        self.assertIsInstance(info["temp_available"], bool)
        self.assertIsInstance(info["is_elevated"], bool)
        self.assertIsInstance(info["is_estimated_temp"], bool)
        self.assertTrue(info["available"])

    def test_cpu_info_values_within_physical_bounds(self):
        info = get_cpu_info()
        self.assertGreaterEqual(info["usage"], 0.0)
        self.assertLessEqual(info["usage"], 100.0)
        self.assertGreaterEqual(info["frequency"], 0.0)
        self.assertGreaterEqual(info["temperature"], 0.0)
        self.assertLessEqual(info["temperature"], 130.0)
        self.assertGreaterEqual(info["power_watts"], 0.0)
        self.assertLessEqual(info["power_watts"], 350.0)

    def test_cpu_tdp_power_curve_scaling(self):
        """Test dynamic TDP curve scaling from idle ~15W to ~160W under 100% load."""
        with patch.object(cpu_module, "is_admin", return_value=False):
            watts_idle, src_idle = _get_cpu_power_watts(0.0)
            watts_mid, src_mid = _get_cpu_power_watts(50.0)
            watts_full, src_full = _get_cpu_power_watts(100.0)

        # Baseline ~15W at idle
        self.assertAlmostEqual(watts_idle, 15.0, delta=1.0)
        self.assertEqual(src_idle, "estimated_tdp_curve")

        # Intermediate load scales monotonically
        self.assertGreater(watts_mid, watts_idle)
        self.assertGreater(watts_full, watts_mid)

        # Full load should approach 160W for Intel Core i7-12700 curve
        self.assertAlmostEqual(watts_full, 160.0, delta=2.0)
        self.assertEqual(src_full, "estimated_tdp_curve")

    def test_cpu_estimated_thermal_model_scaling(self):
        """Test physics-based thermal estimation across typical power envelopes."""
        idle_temp = _estimate_cpu_temperature(15.0)
        self.assertGreaterEqual(idle_temp, 26.0)
        self.assertLessEqual(idle_temp, 32.0)

        load_temp = _estimate_cpu_temperature(125.0)
        self.assertGreater(load_temp, idle_temp)
        self.assertGreaterEqual(load_temp, 54.0)
        self.assertLessEqual(load_temp, 68.0)

        peak_temp = _estimate_cpu_temperature(160.0)
        self.assertGreater(peak_temp, load_temp)
        self.assertGreaterEqual(peak_temp, 68.0)
        self.assertLessEqual(peak_temp, 82.0)

    def test_cpu_temperature_psutil_reading(self):
        mock_psutil = MagicMock()
        mock_entry = MagicMock()
        mock_entry.current = 48.5
        mock_psutil.sensors_temperatures.return_value = {"coretemp": [mock_entry]}

        with patch.object(cpu_module, "psutil", mock_psutil):
            temp, source, err = _get_cpu_temperature()
            self.assertEqual(temp, 48.5)
            self.assertEqual(source, "psutil_coretemp")
            self.assertIsNone(err)

    def test_cpu_temperature_exception_graceful_handling(self):
        """Ensure no unhandled exception is thrown when sensor calls fail."""
        mock_psutil = MagicMock()
        mock_psutil.sensors_temperatures.side_effect = RuntimeError("Driver failure")
        mock_psutil.cpu_percent.return_value = 25.0
        mock_psutil.cpu_freq.return_value = SimpleNamespace(current=3600.0)

        with (
            patch.object(cpu_module, "psutil", mock_psutil),
            patch.object(cpu_module, "is_admin", return_value=False),
            patch("sensors.cpu.os.name", "nt"),
        ):
            temp, source, err = _get_cpu_temperature()
            self.assertEqual(temp, 0.0)
            self.assertEqual(source, "unavailable")
            self.assertIsNotNone(err)

            # Raw hardware query without fallback returns 0.0 and temp_available=False
            info_raw = get_cpu_info(allow_fallback=False)
            self.assertFalse(info_raw["temp_available"])
            self.assertEqual(info_raw["temperature"], 0.0)
            self.assertTrue(info_raw["available"])

            # Default query with fallback provides calibrated estimate and flags
            # is_estimated_temp=True
            info_est = get_cpu_info(allow_fallback=True)
            self.assertFalse(info_est["temp_available"])  # Hardware driver unavailable
            self.assertTrue(info_est["is_estimated_temp"])
            self.assertGreater(info_est["temperature"], 20.0)
            self.assertEqual(info_est["temp_source"], "estimated_thermal_model")
            self.assertTrue(info_est["available"])

    def test_cpu_wmi_cold_boot_package_preference_and_nan_filtering(self):
        fake_sensors = [
            SimpleNamespace(SensorType="Temperature", Name="CPU Core #1", Value=61.2),
            SimpleNamespace(SensorType="Temperature", Name="CPU Package", Value=55.4),
            SimpleNamespace(
                SensorType="Temperature", Name="CPU Core #2", Value=float("nan")
            ),
            SimpleNamespace(SensorType="Power", Name="CPU Package", Value=42.8),
        ]
        fake_wmi_instance = MagicMock()
        fake_wmi_instance.Sensor.return_value = fake_sensors
        fake_wmi = MagicMock()
        fake_wmi.WMI.return_value = fake_wmi_instance
        fake_pythoncom = MagicMock()

        with (
            patch("sensors.cpu.os.name", "nt"),
            patch.object(cpu_module, "is_admin", return_value=True),
            patch.object(cpu_module.time, "monotonic", return_value=3.0),
            patch.dict(sys.modules, {"pythoncom": fake_pythoncom, "wmi": fake_wmi}),
        ):
            reading = cpu_module._read_wmi_cpu_sensors()

        self.assertEqual(reading["temperature"], 55.4)
        self.assertEqual(reading["power_watts"], 42.8)
        self.assertEqual(reading["source"], "wmi_lhm")
        self.assertTrue(cpu_module._wmi_available)
        fake_pythoncom.CoInitializeEx.assert_called_once_with(0)
        fake_pythoncom.CoUninitialize.assert_called_once()

    def test_cpu_wmi_rpc_changed_mode_skips_couninitialize_and_flips_unavailable(self):
        fake_wmi = MagicMock()
        fake_wmi.WMI.return_value.Sensor.return_value = []
        fake_pythoncom = MagicMock()

        class ChangedModeError(Exception):
            hresult = cpu_module._RPC_E_CHANGED_MODE

        fake_pythoncom.CoInitializeEx.side_effect = ChangedModeError(
            "already initialized"
        )
        cpu_module._wmi_available = True

        with (
            patch("sensors.cpu.os.name", "nt"),
            patch.object(cpu_module, "is_admin", return_value=True),
            patch.object(cpu_module.time, "monotonic", return_value=10.0),
            patch.dict(sys.modules, {"pythoncom": fake_pythoncom, "wmi": fake_wmi}),
        ):
            reading = cpu_module._read_wmi_cpu_sensors()

        self.assertEqual(reading["source"], "unavailable")
        self.assertFalse(cpu_module._wmi_available)
        fake_pythoncom.CoUninitialize.assert_not_called()

    def test_cpu_info_reads_wmi_once_and_sanitizes_nan_metrics(self):
        mock_psutil = MagicMock()
        mock_psutil.cpu_percent.return_value = float("nan")
        mock_psutil.cpu_freq.return_value = SimpleNamespace(current=float("inf"))
        mock_psutil.sensors_temperatures.return_value = {}

        with (
            patch.object(cpu_module, "psutil", mock_psutil),
            patch.object(
                cpu_module,
                "_read_wmi_cpu_sensors",
                return_value={
                    "temperature": 50.0,
                    "power_watts": 35.0,
                    "source": "wmi_lhm",
                },
            ) as mock_wmi_read,
        ):
            info = get_cpu_info()

        mock_wmi_read.assert_called_once()
        self.assertEqual(info["usage"], 0.0)
        self.assertEqual(info["frequency"], 0.0)
        self.assertEqual(info["temperature"], 50.0)
        self.assertEqual(info["power_watts"], 35.0)

    def test_admin_elevation_check(self):
        """Verify is_admin() returns a boolean without throwing exceptions."""
        admin_flag = is_admin()
        self.assertIsInstance(admin_flag, bool)

    def test_ram_info_mock_and_keys(self):
        mock_psutil = MagicMock()
        mock_mem = MagicMock()
        mock_mem.total = 32 * (1024**3)
        mock_mem.used = 14 * (1024**3)
        mock_mem.available = 18 * (1024**3)
        mock_mem.percent = 43.75
        mock_psutil.virtual_memory.return_value = mock_mem

        with patch.object(ram_module, "psutil", mock_psutil):
            info = get_ram_info()
            self.assertTrue(
                {
                    "total",
                    "used",
                    "free",
                    "available_bytes",
                    "percent",
                    "available",
                }.issubset(info)
            )
            self.assertEqual(info["percent"], 43.75)
            self.assertEqual(info["available_bytes"], 18 * (1024**3))
            self.assertEqual(info["free"], 18 * (1024**3))
            self.assertTrue(info["available"])

    def test_ram_info_degrades_without_psutil_or_on_nan(self):
        with patch.object(ram_module, "psutil", None):
            info = get_ram_info()
            self.assertFalse(info["available"])
            self.assertEqual(info["available_bytes"], 0)

        mock_psutil = MagicMock()
        mock_psutil.virtual_memory.return_value = SimpleNamespace(
            total=100, used=50, available=50, percent=float("nan")
        )
        with patch.object(ram_module, "psutil", mock_psutil):
            info = get_ram_info()
            self.assertFalse(info["available"])

    def test_disk_info_mock_and_keys(self):
        mock_psutil = MagicMock()
        mock_disk = MagicMock()
        mock_disk.total = 1000 * (1024**3)
        mock_disk.used = 450 * (1024**3)
        mock_disk.free = 550 * (1024**3)
        mock_disk.percent = 45.0
        mock_psutil.disk_usage.return_value = mock_disk

        with patch.object(disk_module, "psutil", mock_psutil):
            info = get_disk_info()
            self.assertTrue(
                {"mount", "total", "used", "free", "percent", "available"}.issubset(
                    info
                )
            )
            self.assertEqual(info["percent"], 45.0)
            self.assertTrue(info["available"])

    def test_disk_system_drive_sanitization_and_unavailable_degradation(self):
        with patch("sensors.disk.os.name", "nt"):
            with patch.dict(os.environ, {"SystemDrive": "D:\\\\"}):
                self.assertEqual(get_system_drive_mount(), "D:\\")
            with patch.dict(os.environ, {"SystemDrive": ""}):
                self.assertEqual(get_system_drive_mount(), "C:\\")

        with patch.object(disk_module, "psutil", None):
            info = get_disk_info("C:\\")
            self.assertFalse(info["available"])
            self.assertEqual(info["percent"], 0.0)

    def test_gpu_info_fallback(self):
        "Verify get_gpu_info gracefully degrades without throwing when NVML is missing."
        with patch.object(gpu_module, "_ensure_nvml", return_value=False):
            info = get_gpu_info()
            self.assertIn("name", info)
            self.assertIn("usage", info)
            self.assertIn("temperature", info)
            self.assertIn("vram_used", info)
            self.assertIn("vram_total", info)
            self.assertIn("power_watts", info)
            self.assertIn("available", info)
            self.assertIn("is_cached", info)

    def test_gpu_gpustat_none_fields_and_cache_flag(self):
        stub = MagicMock()
        stub.GPUStatCollection.new_query.return_value.jsonify.return_value = {
            "gpus": [
                {
                    "name": None,
                    "memory.used": None,
                    "memory.total": None,
                    "utilization.gpu": None,
                    "usage": 25.0,
                    "temperature.gpu": None,
                }
            ]
        }
        with (
            patch.object(gpu_module, "_ensure_nvml", return_value=False),
            patch.dict(sys.modules, {"gpustat": stub}),
        ):
            first = get_gpu_info()
            second = get_gpu_info()

        self.assertTrue(first["available"])
        self.assertFalse(first["is_cached"])
        self.assertEqual(first["name"], "NVIDIA GPU")
        self.assertEqual(first["vram_used"], 0)
        self.assertEqual(first["vram_total"], 0)
        self.assertEqual(first["usage"], 25.0)
        self.assertEqual(first["temperature"], 0.0)

        self.assertTrue(second["is_cached"])
        self.assertEqual(second["sampled_monotonic"], first["sampled_monotonic"])

    def test_gpu_nvml_zero_devices_and_mid_session_recovery(self):
        fake_pynvml = MagicMock()
        fake_pynvml.NVML_TEMPERATURE_GPU = 0
        fake_pynvml.NVML_CLOCK_GRAPHICS = 0
        fake_pynvml.nvmlDeviceGetCount.return_value = 0

        with patch.dict(sys.modules, {"pynvml": fake_pynvml}):
            self.assertFalse(gpu_module._ensure_nvml())
            self.assertFalse(gpu_module._nvml_initialized)
            fake_pynvml.nvmlShutdown.assert_called_once()

            # Simulate recovery after retry window expires
            gpu_module._nvml_retry_at = 0.0
            fake_pynvml.nvmlShutdown.reset_mock()
            fake_pynvml.nvmlDeviceGetCount.return_value = 1
            fake_pynvml.nvmlDeviceGetHandleByIndex.return_value = "HANDLE_0"
            fake_pynvml.nvmlDeviceGetName.side_effect = [
                RuntimeError("GPU reset"),
                b"RTX 5070",
            ]
            fake_pynvml.nvmlDeviceGetUtilizationRates.return_value = SimpleNamespace(
                gpu=40
            )
            fake_pynvml.nvmlDeviceGetMemoryInfo.return_value = SimpleNamespace(
                used=1024, total=8192
            )
            fake_pynvml.nvmlDeviceGetTemperature.return_value = 55
            fake_pynvml.nvmlDeviceGetPowerUsage.return_value = 120000
            fake_pynvml.nvmlDeviceGetClockInfo.return_value = 2100

            with patch.dict(sys.modules, {"gpustat": None}):
                degraded = get_gpu_info()
            self.assertFalse(degraded["available"])
            self.assertFalse(gpu_module._nvml_initialized)
            fake_pynvml.nvmlShutdown.assert_called()

            recovered = get_gpu_info()
            self.assertTrue(recovered["available"])
            self.assertFalse(recovered["is_cached"])
            self.assertEqual(recovered["name"], "RTX 5070")
            self.assertEqual(recovered["power_watts"], 120.0)

    def test_get_network_info(self):
        info = get_network_info()
        self.assertIsInstance(info, dict)
        self.assertIn("available", info)
        if info["available"]:
            self.assertIn("bytes_sent", info)
            self.assertIn("bytes_recv", info)
            self.assertIn("upload_speed_bps", info)
            self.assertIn("download_speed_bps", info)
            self.assertIn("upload_bytes_per_sec", info)
            self.assertIn("download_bytes_per_sec", info)

    def test_network_info_monotonic_deltas_reset_clamp_and_none_counters(self):
        mock_psutil = MagicMock()
        mock_psutil.net_io_counters.side_effect = [
            SimpleNamespace(bytes_sent=1000, bytes_recv=2000),
            SimpleNamespace(bytes_sent=3000, bytes_recv=6000),
            SimpleNamespace(
                bytes_sent=500, bytes_recv=1000
            ),  # NIC reset / counter wrap
            None,
        ]

        with (
            patch.object(network_module, "psutil", mock_psutil),
            patch.object(
                network_module.time, "monotonic", side_effect=[10.0, 12.0, 14.0, 16.0]
            ),
        ):
            first = get_network_info()
            second = get_network_info()
            wrapped = get_network_info()
            missing = get_network_info()

        self.assertTrue(first["available"])
        self.assertEqual(first["upload_speed_bps"], 0.0)
        self.assertEqual(first["upload_bytes_per_sec"], 0.0)

        self.assertEqual(second["upload_speed_bps"], 1000.0)
        self.assertEqual(second["download_speed_bps"], 2000.0)
        self.assertEqual(second["upload_bytes_per_sec"], 1000.0)
        self.assertEqual(second["download_bytes_per_sec"], 2000.0)

        self.assertTrue(wrapped["available"])
        self.assertEqual(wrapped["upload_speed_bps"], 0.0)
        self.assertEqual(wrapped["download_speed_bps"], 0.0)

        self.assertFalse(missing["available"])
        self.assertEqual(missing["bytes_sent"], 0)

    def test_compute_worker_bad_cli_args_emit_json_error_without_launching_gui(self):
        for args in (
            ["--compute-worker", "cpu"],
            ["--compute-worker", "cpu", "bad", "10"],
        ):
            proc = subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "app.py"), *args],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["event"], "error")


if __name__ == "__main__":
    unittest.main()
