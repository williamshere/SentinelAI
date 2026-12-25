"""
test_settings_view.py - Validates Settings View layout, QScrollArea wrapping,
card ID scoping, settings components, and UI widget regression checks.
"""

import math
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402


def _get_app():
    return QApplication.instance() or QApplication([])


class TestSettingsViewStructure(unittest.TestCase):
    def setUp(self):
        with open(PROJECT_ROOT / "ui" / "dashboard.py", "r", encoding="utf-8") as f:
            self.dashboard_code = f.read()

    def test_scroll_area_wrapping(self):
        """Ensures the settings view wraps content in a responsive QScrollArea."""
        self.assertIn("scroll = QScrollArea()", self.dashboard_code)
        self.assertIn("scroll.setWidgetResizable(True)", self.dashboard_code)
        self.assertIn("scroll.setWidget(container)", self.dashboard_code)
        self.assertIn("return scroll", self.dashboard_code)

    def test_scoped_card_ids(self):
        (
            "Ensures all settings cards use scoped "
            "QSS object names to prevent style leakage."
        )
        card_ids = [
            "cardSysArch",
            "cardAiEngine",
            "cardTelemetryDb",
            "cardAlertThresh",
            "cardAutostart",
            "cardDrivers",
        ]
        self.assertIn("QFrame#{card_id}", self.dashboard_code)
        self.assertIn("QFrame#cardAutostart", self.dashboard_code)
        self.assertIn("QFrame#cardDrivers", self.dashboard_code)
        for cid in card_ids:
            self.assertIn(cid, self.dashboard_code, f"Missing card ID {cid}")

    def test_label_border_reset(self):
        """Ensures child QLabels explicitly reset borders and padding."""
        self.assertIn("border: none;", self.dashboard_code)
        self.assertIn("background: transparent;", self.dashboard_code)
        self.assertIn("padding: 0px;", self.dashboard_code)

    def test_dynamic_indicators(self):
        "Ensures dynamic driver indicators are referenced for live telemetry updates."
        self.assertIn("self.settings_cpu_driver_val", self.dashboard_code)
        self.assertIn("self.settings_elevation_val", self.dashboard_code)
        self.assertIn("self.settings_cpu_power_val", self.dashboard_code)
        self.assertIn("self.settings_autostart_status", self.dashboard_code)

    def test_interactive_action_buttons(self):
        (
            "Ensures both Auto-Start and Driver Audit "
            "buttons exist and connect to handlers."
        )
        self.assertIn(
            "btn_autostart.clicked.connect(on_toggle_clicked)", self.dashboard_code
        )
        self.assertIn(
            "btn_open_drivers.clicked.connect(self._show_drivers_dialog)",
            self.dashboard_code,
        )

    def test_resilient_icon_paths(self):
        (
            "Ensures the application tray icon searches _MEIPASS and executable root "
            "for PyInstaller."
        )
        self.assertIn('getattr(sys, "_MEIPASS"', self.dashboard_code)
        self.assertIn("Path(sys.executable).resolve().parent", self.dashboard_code)


class TestChartWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def test_max_points_one_no_zero_division(self):
        from ui.chart_widget import TelemetryChartWidget

        chart = TelemetryChartWidget(max_points=1)
        chart.resize(200, 180)
        chart.add_snapshot(50.0, 60.0, 70.0)
        img = QImage(200, 180, QImage.Format_ARGB32)
        painter = QPainter(img)
        try:
            chart._draw_series(
                painter, chart.cpu_data, QColor("#06b6d4"), 10, 10, 150, 100
            )
        finally:
            painter.end()
        chart.close()
        chart.deleteLater()

    def test_non_finite_filtering_and_clamping(self):
        from ui.chart_widget import HistoryChartWidget, TelemetryChartWidget

        chart = TelemetryChartWidget(max_points=10)
        chart.add_snapshot(float("nan"), float("inf"), -20.0)
        self.assertEqual(list(chart.cpu_data), [0.0])
        self.assertEqual(list(chart.ram_data), [0.0])
        self.assertEqual(list(chart.gpu_data), [0.0])

        chart.load_history(
            [
                {"cpu_usage": 150.0, "ram_percent": -5.0, "gpu_usage": float("nan")},
                {"cpu_usage": None, "ram_percent": float("-inf"), "gpu_usage": 42.5},
            ]
        )
        self.assertEqual(list(chart.cpu_data), [100.0, 0.0])
        self.assertEqual(list(chart.ram_data), [0.0, 0.0])
        self.assertEqual(list(chart.gpu_data), [0.0, 42.5])
        chart.close()
        chart.deleteLater()

        hchart = HistoryChartWidget()
        hchart.set_series(
            [
                ("2026-01-01 00:00:00", 40.0),
                ("2026-01-01 00:01:00", float("nan")),
                ("2026-01-01 00:02:00", float("inf")),
                ("2026-01-01 00:03:00", 55.0),
            ]
        )
        self.assertEqual(len(hchart._points), 2)
        self.assertTrue(all(math.isfinite(v) for _, v in hchart._points))
        hchart.close()
        hchart.deleteLater()


class TestStressLabFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_gpu_temperature_uses_active_settings_and_cached_gpustat(self):
        from core.settings import validate
        from ui.stress_lab import StressLab

        lab = StressLab(validate({"refresh_ms": 1000}))
        lab.active_settings = validate({"refresh_ms": 1000})
        lab.update_metrics(
            {
                "cpu": {"usage": None, "temperature": 45.0, "temp_available": True},
                "gpu": {
                    "available": True,
                    "usage": None,
                    "temperature": 62.0,
                    "sampled_monotonic": time.monotonic() - 3.5,
                    "source": "gpustat",
                },
                "ram": {"percent": 20.0},
            }
        )
        self.assertEqual(lab.temperature("gpu"), 62.0)

        # Uncached reading older than active_settings refresh_ms (1s) is rejected
        lab.update_metrics(
            {
                "cpu": {"usage": 10.0, "temperature": 45.0, "temp_available": True},
                "gpu": {
                    "available": True,
                    "usage": 10.0,
                    "temperature": 62.0,
                    "sampled_monotonic": time.monotonic() - 3.5,
                },
                "ram": {"percent": 20.0},
            }
        )
        self.assertIsNone(lab.temperature("gpu"))
        lab.close()
        lab.deleteLater()

    def test_ipc_fallback_and_unique_filenames_and_stop_clears_state(self):
        from core.settings import validate
        from ui.stress_lab import StressLab

        lab = StressLab(
            validate({"stress_seconds": 5, "stress_workers": 2, "stress_load": 10})
        )
        lab.update_metrics(
            {
                "cpu": {"usage": 10.0, "temperature": 45.0, "temp_available": True},
                "gpu": {"available": False},
                "ram": {"percent": 20.0},
            }
        )
        procs = []

        def make_proc(*args, **kwargs):
            p = MagicMock()
            p.state.return_value = 0  # NotRunning
            procs.append(p)
            return p

        with (
            patch.object(lab.ipc_dir, "isValid", return_value=False),
            patch("ui.stress_lab.QProcess", side_effect=make_proc),
        ):
            lab.start()
            fallback_dir = lab._fallback_ipc_dir
            self.assertIsNotNone(fallback_dir)
            self.assertTrue(Path(fallback_dir).exists())
            paths = list(lab.output_paths.values())
            self.assertEqual(len(paths), 2)
            self.assertEqual(len(set(paths)), 2)

            lab.rates[procs[0]] = ("cpu", 123.4, "MH/s")
            lab.completed.add(procs[0])
            lab.stop("Stopped by test")
            self.assertEqual(lab.rates, {})
            self.assertEqual(lab.completed, set())
            self.assertEqual(lab.report["throughput"]["cpu"]["rate"], 123.4)

        lab.close()
        self.assertFalse(Path(fallback_dir).exists())
        lab.deleteLater()


class TestDashboardWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def _make_dashboard(self):
        from core.settings import validate
        import ui.dashboard as dash_mod

        fake_db = MagicMock()
        fake_db.get_recent_metrics.return_value = []
        fake_db.get_recent_alerts.return_value = []
        fake_db.get_recent_gaming_sessions.return_value = []

        with (
            patch.object(dash_mod, "DatabaseManager", return_value=fake_db),
            patch.object(dash_mod, "load_settings", return_value=validate({})),
            patch.object(dash_mod.TelemetryWorker, "start", return_value=None),
            patch.object(dash_mod.TelemetryWorker, "isRunning", return_value=False),
            patch.object(dash_mod.TelemetryWorker, "stop", return_value=None),
        ):
            win = dash_mod.SentinelDashboard()
        return win

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_autostart_failure_preserves_status_and_reports_error(self):
        import ui.dashboard as dash_mod

        win = self._make_dashboard()
        try:
            with patch.object(
                dash_mod,
                "toggle_autostart",
                return_value=(False, False, "Registry access denied"),
            ):
                btns = [
                    b
                    for b in win.settings_view.findChildren(QPushButton)
                    if "Auto-Start" in b.text()
                ]
                self.assertEqual(len(btns), 1)
                initial_btn_text = btns[0].text()
                btns[0].click()
                self.assertEqual(btns[0].text(), initial_btn_text)
                self.assertIn(
                    "Registry access denied", win.settings_autostart_status.text()
                )
        finally:
            win._is_quitting = True
            win.close()
            win.deleteLater()

    def test_metrics_none_values_and_wmi_power_live_update(self):
        win = self._make_dashboard()
        try:
            win.show()
            self.app.processEvents()
            win.handle_metrics_update(
                {
                    "cpu": {
                        "usage": None,
                        "frequency": None,
                        "temperature": None,
                        "power_watts": None,
                        "temp_available": False,
                        "is_estimated_temp": False,
                        "power_source": "wmi_ohm_power",
                    },
                    "ram": {"used": None, "total": None, "percent": None},
                    "disk": {
                        "used": None,
                        "total": None,
                        "percent": None,
                        "mount": None,
                    },
                    "gpu": {
                        "available": True,
                        "name": None,
                        "usage": None,
                        "temperature": None,
                        "vram_used": None,
                        "vram_total": None,
                        "power_watts": None,
                    },
                    "network": {
                        "available": True,
                        "upload_speed_bps": None,
                        "download_speed_bps": None,
                    },
                }
            )
            self.assertIn(
                "WMI Sensor (wmi_ohm_power)", win.settings_cpu_power_val.text()
            )
        finally:
            win._is_quitting = True
            win.close()
            win.deleteLater()

    def test_toggle_game_mode_sends_single_toast(self):
        win = self._make_dashboard()
        try:
            with patch.object(win, "send_toast_notification") as mock_toast:
                win._toggle_game_mode()
                self.assertEqual(mock_toast.call_count, 1)
                win._toggle_game_mode()
                self.assertEqual(mock_toast.call_count, 2)
        finally:
            win._is_quitting = True
            win.close()
            win.deleteLater()

    def test_clear_chat_ignores_stale_worker_response(self):
        win = self._make_dashboard()
        try:
            stale_worker = MagicMock()
            stale_worker.history_generation = win._chat_history_generation
            stale_worker.chat_engine.history = [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "stale"},
            ]
            win.chat_worker = stale_worker
            win._chat_busy = True

            win._clear_chat_history()
            self.assertFalse(win._chat_busy)
            self.assertIsNone(win.chat_worker)
            count_after_clear = win.chat_layout.count()

            with patch.object(win, "sender", return_value=stale_worker):
                win._on_chat_response_ready({"content": "stale reply"})
            self.assertEqual(win.chat_layout.count(), count_after_clear)
        finally:
            win._is_quitting = True
            win.close()
            win.deleteLater()

    def test_run_action_guards_deleted_button_and_force_exit_hides_tray(self):
        win = self._make_dashboard()
        try:
            btn = QPushButton("temp")
            btn.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()

            called = []
            with patch("ui.dashboard.ActionWorker") as mock_worker_cls:
                worker = MagicMock()
                mock_worker_cls.return_value = worker
                win._run_action(btn, lambda: "ok", lambda res: called.append(res))
                on_result = worker.result_ready.connect.call_args[0][0]
                finished = worker.finished.connect.call_args[0][0]
                on_result("ok")
                finished()
            self.assertEqual(called, [])
            self.assertEqual(win._actions, [])

            win.tray_icon = MagicMock()
            win.tray_icon.isVisible.return_value = True
            with (
                patch.object(win.chat_watchdog, "stop") as mock_wd_stop,
                patch("ui.dashboard.QApplication.quit") as mock_quit,
            ):
                win._force_exit()
                mock_wd_stop.assert_called()
                win.tray_icon.hide.assert_called()
                mock_quit.assert_called_once()
        finally:
            win._is_quitting = True
            win.close()
            win.deleteLater()


if __name__ == "__main__":
    unittest.main()

