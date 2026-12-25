(
    "\ntests/test_alert_manager.py - Unit tests for Sentinel AI alert debouncing and "
    "notification dispatch.\nValidates hysteresis threshold boundaries, state "
    "transitions, units formatting,\nand automated critical alert notification "
    "callback triggers.\n"
)

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ui.alert_manager import AlertManager, AlertState  # noqa: E402


class TestAlertManager(unittest.TestCase):
    def test_initial_state_normal(self):
        am = AlertManager(hysteresis_delta=3.0)
        changed, state, msg = am.evaluate("cpu", 50.0, 80.0, 90.0)
        self.assertFalse(changed)
        self.assertEqual(state, AlertState.NORMAL)
        self.assertIsNone(msg)

    def test_warning_escalation(self):
        am = AlertManager(hysteresis_delta=3.0)
        changed, state, msg = am.evaluate("cpu", 82.0, 80.0, 90.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.WARNING)
        self.assertEqual(msg, "CPU High: 82.0%")

        # Fluctuation above threshold should not re-trigger
        changed2, state2, msg2 = am.evaluate("cpu", 84.0, 80.0, 90.0)
        self.assertFalse(changed2)
        self.assertEqual(state2, AlertState.WARNING)
        self.assertIsNone(msg2)

    def test_critical_escalation_and_notification_callback(self):
        mock_cb = MagicMock()
        am = AlertManager(hysteresis_delta=3.0, notification_callback=mock_cb)

        # Escalate to critical
        changed, state, msg = am.evaluate("gpu_temp", 86.5, 75.0, 85.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertEqual(msg, "GPU_TEMP Critical: 86.5°C")

        # Verify callback invoked with exact parameters
        mock_cb.assert_called_once_with(
            "gpu_temp", "GPU_TEMP Critical: 86.5°C", AlertState.CRITICAL
        )

        # Re-evaluating in critical should not re-trigger callback
        mock_cb.reset_mock()
        changed2, state2, _ = am.evaluate("gpu_temp", 88.0, 75.0, 85.0)
        self.assertFalse(changed2)
        self.assertEqual(state2, AlertState.CRITICAL)
        mock_cb.assert_not_called()

    def test_hysteresis_recovery(self):
        am = AlertManager(hysteresis_delta=3.0)
        am.evaluate("cpu", 85.0, 80.0, 90.0)  # WARNING

        # Value dropping slightly below threshold (78%) is within hysteresis (80 - 3 =
        # 77)
        # Should stay in WARNING
        changed, state, _ = am.evaluate("cpu", 78.5, 80.0, 90.0)
        self.assertFalse(changed)
        self.assertEqual(state, AlertState.WARNING)

        # Value dropping below hysteresis boundary (<77%) normalizes
        changed2, state2, msg2 = am.evaluate("cpu", 76.0, 80.0, 90.0)
        self.assertTrue(changed2)
        self.assertEqual(state2, AlertState.NORMAL)
        self.assertEqual(msg2, "CPU Normalized: 76.0%")

    def test_missing_reading_does_not_clear_existing_alert(self):
        am = AlertManager()
        am.evaluate("gpu_temp", 90.0, 75.0, 85.0)

        changed, state, message = am.evaluate("gpu_temp", None, 75.0, 85.0)

        self.assertFalse(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertIsNone(message)

    def test_units_formatting_temperature_vs_percentage(self):
        am = AlertManager()
        # Temperature metric gets °C
        _, _, msg_temp = am.evaluate("cpu_temp", 88.0, 75.0, 85.0)
        self.assertIn("°C", msg_temp)

        # Percentage metric gets %
        _, _, msg_ram = am.evaluate("ram_usage", 92.0, 80.0, 90.0)
        self.assertIn("%", msg_ram)

    def test_first_alert_fires_soon_after_boot(self):
        # Regression: a first WARNING/CRITICAL firing within debounce_seconds
        # of boot was silently swallowed because "never fired" defaulted to
        # 0.0 (i.e. "fired at boot"). Patching monotonic to a small value
        # simulates a freshly booted machine.
        mock_cb = MagicMock()
        am = AlertManager(hysteresis_delta=3.0, notification_callback=mock_cb)
        with patch("ui.alert_manager.time.monotonic", return_value=5.0):
            changed, state, msg = am.evaluate("gpu_temp", 86.5, 75.0, 85.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertEqual(msg, "GPU_TEMP Critical: 86.5°C")
        mock_cb.assert_called_once_with(
            "gpu_temp", "GPU_TEMP Critical: 86.5°C", AlertState.CRITICAL
        )

        # Debounce still works: recovering and re-escalating inside the
        # window is still suppressed.
        with patch("ui.alert_manager.time.monotonic", return_value=30.0):
            changed2, state2, _ = am.evaluate("gpu_temp", 50.0, 75.0, 85.0)
        self.assertTrue(changed2)
        self.assertEqual(state2, AlertState.NORMAL)
        with patch("ui.alert_manager.time.monotonic", return_value=40.0):
            changed3, state3, msg3 = am.evaluate("gpu_temp", 86.5, 75.0, 85.0)
        self.assertFalse(changed3)
        self.assertEqual(state3, AlertState.CRITICAL)
        self.assertIsNone(msg3)
        mock_cb.assert_called_once()

    def test_critical_to_warning_hysteresis_step_down(self):
        am = AlertManager(hysteresis_delta=3.0)
        with patch("ui.alert_manager.time.monotonic", return_value=10.0):
            changed, state, _ = am.evaluate("cpu", 92.0, 80.0, 90.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.CRITICAL)

        # Within critical hysteresis band [87, 90) -> remains CRITICAL
        changed, state, msg = am.evaluate("cpu", 88.0, 80.0, 90.0)
        self.assertFalse(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertIsNone(msg)

        # Drops below crit - delta (87) while still >= warn - delta (77) -> steps down
        # to WARNING
        with patch("ui.alert_manager.time.monotonic", return_value=12.0):
            changed, state, msg = am.evaluate("cpu", 85.0, 80.0, 90.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.WARNING)
        self.assertEqual(msg, "CPU High: 85.0%")

        # Drops below warn - delta (77) -> NORMAL
        with patch("ui.alert_manager.time.monotonic", return_value=14.0):
            changed, state, msg = am.evaluate("cpu", 76.0, 80.0, 90.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.NORMAL)
        self.assertEqual(msg, "CPU Normalized: 76.0%")

    def test_warning_to_critical_escalation_not_suppressed_by_debounce(self):
        mock_cb = MagicMock()
        am = AlertManager(
            hysteresis_delta=3.0, debounce_seconds=60.0, notification_callback=mock_cb
        )

        with patch("ui.alert_manager.time.monotonic", return_value=10.0):
            changed1, state1, msg1 = am.evaluate("gpu_temp", 78.0, 75.0, 85.0)
        self.assertTrue(changed1)
        self.assertEqual(state1, AlertState.WARNING)
        self.assertEqual(msg1, "GPU_TEMP High: 78.0°C")
        mock_cb.assert_not_called()

        # Escalating WARNING -> CRITICAL inside debounce_seconds must fire immediately
        with patch("ui.alert_manager.time.monotonic", return_value=20.0):
            changed2, state2, msg2 = am.evaluate("gpu_temp", 87.0, 75.0, 85.0)
        self.assertTrue(changed2)
        self.assertEqual(state2, AlertState.CRITICAL)
        self.assertEqual(msg2, "GPU_TEMP Critical: 87.0°C")
        mock_cb.assert_called_once_with(
            "gpu_temp", "GPU_TEMP Critical: 87.0°C", AlertState.CRITICAL
        )

    def test_nan_and_inf_readings_ignored(self):
        mock_cb = MagicMock()
        am = AlertManager(notification_callback=mock_cb)

        for bad in (float("nan"), float("inf"), float("-inf")):
            changed, state, msg = am.evaluate("cpu", bad, 80.0, 90.0)
            self.assertFalse(changed)
            self.assertEqual(state, AlertState.NORMAL)
            self.assertIsNone(msg)
        mock_cb.assert_not_called()

        # Also must not clear an existing alert
        am.evaluate("cpu", 95.0, 80.0, 90.0)
        changed, state, msg = am.evaluate("cpu", math.nan, 80.0, 90.0)
        self.assertFalse(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertIsNone(msg)

    def test_game_mode_dnd_suppresses_critical_notifications_by_default(self):
        mock_cb = MagicMock()
        am = AlertManager(notification_callback=mock_cb, game_mode=True)
        self.assertFalse(am.allow_critical_in_game_mode)

        changed, state, msg = am.evaluate("gpu_temp", 90.0, 75.0, 85.0)
        self.assertTrue(changed)
        self.assertEqual(state, AlertState.CRITICAL)
        self.assertEqual(msg, "GPU_TEMP Critical: 90.0°C")
        mock_cb.assert_not_called()

        # Disabling Game Mode restores critical notification delivery
        am2 = AlertManager(
            notification_callback=mock_cb,
            game_mode=True,
            allow_critical_in_game_mode=True,
        )
        changed2, state2, _ = am2.evaluate("gpu_temp", 90.0, 75.0, 85.0)
        self.assertTrue(changed2)
        self.assertEqual(state2, AlertState.CRITICAL)
        mock_cb.assert_called_once()


if __name__ == "__main__":
    unittest.main()

