"""
tests/test_driver_manager.py - Unit tests for Sentinel AI Driver & Firmware Manager.
Validates driver inventory scanning, subsystem categorization, and PnP update triggers.
"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.driver_manager import DriverManager  # noqa: E402


class TestDriverManager(unittest.TestCase):
    def setUp(self):
        self.dm = DriverManager()

    def test_scan_drivers_structure(self):
        drivers = self.dm.scan_drivers()
        self.assertIsInstance(drivers, list)

        for d in drivers:
            self.assertIn("device_name", d)
            self.assertIn("category", d)
            self.assertIn("version", d)
            self.assertIn("driver_date", d)
            self.assertIn("status", d)

    def test_display_driver_is_reported_when_present(self):
        drivers = self.dm.scan_drivers()
        gpu_drivers = [
            d
            for d in drivers
            if "5070" in d["device_name"] or "Display" in d["category"]
        ]
        for gpu in gpu_drivers:
            self.assertIn("Display", gpu["category"])

    def test_format_driver_entries_categorization(self):
        raw_items = [
            {
                "DeviceName": "NVIDIA RTX 5070",
                "DeviceClass": "Display",
                "DriverVersion": "572.16",
                "DriverDate": "20260815000000.000000-000",
            },
            {
                "DeviceName": "Intel Wi-Fi 6E",
                "DeviceClass": "Net",
                "DriverVersion": "23.40.0.4",
                "DriverDate": "20260510000000.000000-000",
            },
            {
                "DeviceName": "NVMe Controller",
                "DeviceClass": "SCSIAdapter",
                "DriverVersion": "10.0.1",
                "DriverDate": "20260101000000.000000-000",
            },
        ]
        formatted = self.dm._format_driver_entries(raw_items)
        self.assertEqual(len(formatted), 3)
        self.assertEqual(formatted[0]["category"], "Display / GPU")
        self.assertEqual(formatted[1]["category"], "Network / LAN")
        self.assertEqual(formatted[2]["category"], "Storage Controller")
        self.assertEqual(formatted[0]["driver_date"], "2026-08-15")
        self.assertEqual(formatted[1]["driver_date"], "2026-05-10")
        self.assertEqual(formatted[2]["driver_date"], "2026-01-01")

    def test_format_driver_date_variants(self):
        raw_items = [
            {"DeviceName": "A", "DeviceClass": "Display", "DriverDate": "2025-11-04"},
            {
                "DeviceName": "B",
                "DeviceClass": "Net",
                "DriverDate": "/Date(1786752000000)/",
            },
            {
                "DeviceName": "C",
                "DeviceClass": "System",
                "DriverDate": "2024-03-09T12:34:56",
            },
            {"DeviceName": "D", "DeviceClass": "MEDIA", "DriverDate": None},
            {"DeviceName": "E", "DeviceClass": "hdc", "DriverDate": "invalid"},
        ]
        formatted = self.dm._format_driver_entries(raw_items)
        self.assertEqual(
            [d["driver_date"] for d in formatted],
            [
                "2025-11-04",
                "2026-08-15",
                "2024-03-09",
                "Unknown",
                "Unknown",
            ],
        )

    def test_scan_drivers_mocked_wmi_has_no_truncation(self):
        payload = [
            {
                "DeviceName": f"Device {i}",
                "DeviceClass": "System" if i < 45 else "Display",
                "DriverVersion": "1.0",
                "DriverDate": "2026-08-15",
                "Manufacturer": "Test",
            }
            for i in range(50)
        ]
        with (
            patch("core.driver_manager.os.name", "nt"),
            patch.object(
                self.dm, "_query_wmi_drivers", return_value=payload
            ) as mock_query,
        ):
            drivers = self.dm.scan_drivers()
        self.assertEqual(len(drivers), 50)
        self.assertEqual(drivers[-1]["category"], "Display / GPU")
        mock_query.assert_called_once_with()

    def test_query_wmi_drivers_filters_and_cleans_com(self):
        class Driver:
            def __init__(self, name, device_class):
                self.DeviceName = name
                self.DeviceClass = device_class
                self.DriverVersion = "1.0"
                self.DriverDate = "20260815000000.000000-000"
                self.Manufacturer = "Test"
                self.IsSigned = True

        class WmiModule:
            @staticmethod
            def WMI():
                class Cim:
                    @staticmethod
                    def Win32_PnPSignedDriver():
                        return [
                            Driver("GPU", "Display"),
                            Driver("Ignored", "Mouse"),
                        ]

                return Cim()

        class PythoncomModule:
            initialized = False
            uninitialized = False

            @classmethod
            def CoInitialize(cls):
                cls.initialized = True

            @classmethod
            def CoUninitialize(cls):
                cls.uninitialized = True

        modules = __import__("sys").modules
        with patch.dict(modules, {"wmi": WmiModule, "pythoncom": PythoncomModule}):
            drivers = self.dm._query_wmi_drivers()

        self.assertEqual(len(drivers), 1)
        self.assertEqual(drivers[0]["DeviceName"], "GPU")
        self.assertTrue(PythoncomModule.initialized)
        self.assertTrue(PythoncomModule.uninitialized)

    def test_launch_device_manager_uses_startfile_and_handles_failure(self):
        with patch("core.driver_manager.os.name", "posix"):
            self.assertFalse(self.dm.launch_device_manager())
        with (
            patch("core.driver_manager.os.name", "nt"),
            patch("core.driver_manager.os.startfile", create=True) as mock_startfile,
        ):
            self.assertTrue(self.dm.launch_device_manager())
            mock_startfile.assert_called_once_with("devmgmt.msc")
        with (
            patch("core.driver_manager.os.name", "nt"),
            patch(
                "core.driver_manager.os.startfile",
                side_effect=OSError("missing"),
                create=True,
            ),
        ):
            self.assertFalse(self.dm.launch_device_manager())

    def test_scan_hardware_changes(self):
        with patch("core.driver_manager.os.name", "posix"):
            ok, msg = self.dm.scan_for_hardware_changes()
        self.assertFalse(ok)
        self.assertIn("scan", msg.lower())


if __name__ == "__main__":
    unittest.main()
