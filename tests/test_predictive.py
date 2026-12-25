(
    "\ntests/test_predictive.py - Comprehensive unit tests for Sentinel AI Predictive "
    "Hardware Failure Analysis.\nCovers thermal degradation calculations, 360mm AIO "
    "calibration, GPU hotspot evaluation,\nNVMe lifespan projections, and SQLite "
    "database baseline persistence.\n"
)

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.predictive import (  # noqa: E402
    AIO_360_CRITICAL_THETA,
    AIO_360_NOMINAL_THETA,
    AIO_360_WARNING_THETA,
    PredictiveAssessment,
    PredictiveEngine,
)
from database.manager import DatabaseManager  # noqa: E402
from sensors.storage_health import get_storage_health  # noqa: E402


class TestPredictiveEngine(unittest.TestCase):
    def setUp(self):
        self.engine = PredictiveEngine(ambient_c=24.0)

    def test_thermal_resistance_low_power_fallback(self):
        # Under low power (<30W), returns nominal AIO baseline to avoid noise
        theta = self.engine.calculate_thermal_resistance(temp_c=35.0, power_watts=15.0)
        self.assertEqual(theta, AIO_360_NOMINAL_THETA)

    def test_thermal_resistance_sustained_load(self):
        # Sustained load: 60°C at 150W (ambient 24°C) -> (60-24)/150 = 36/150 = 0.24
        # °C/W
        theta = self.engine.calculate_thermal_resistance(temp_c=60.0, power_watts=150.0)
        self.assertAlmostEqual(theta, 0.24, places=2)

    def test_cooling_efficiency_scaling(self):
        # Nominal resistance yields 100% efficiency
        eff_nominal, status_nom = self.engine.calculate_cooling_efficiency(
            AIO_360_NOMINAL_THETA
        )
        self.assertEqual(eff_nominal, 100.0)
        self.assertIn("Optimal", status_nom)

        # Warning threshold (0.29 °C/W) yields 75% efficiency
        eff_warn, status_warn = self.engine.calculate_cooling_efficiency(
            AIO_360_WARNING_THETA
        )
        self.assertAlmostEqual(eff_warn, 75.0, places=1)

        # Critical threshold (0.38 °C/W) yields 40% efficiency
        eff_crit, status_crit = self.engine.calculate_cooling_efficiency(
            AIO_360_CRITICAL_THETA
        )
        self.assertAlmostEqual(eff_crit, 40.0, places=1)

    def test_gpu_hotspot_evaluation(self):
        # Healthy contact: edge 60°C, hotspot 72°C -> delta 12°C
        delta, status = self.engine.evaluate_gpu_hotspot(
            edge_temp=60.0, hotspot_temp=72.0
        )
        self.assertEqual(delta, 12.0)
        self.assertEqual(status, "Optimal Die Contact")

        # Zero delta (hotspot == edge) must not be discarded as unavailable
        delta_zero, status_zero = self.engine.evaluate_gpu_hotspot(
            edge_temp=65.0, hotspot_temp=65.0
        )
        self.assertEqual(delta_zero, 0.0)
        self.assertEqual(status_zero, "Optimal Die Contact")

        # Early pump-out: edge 65°C, hotspot 84°C -> delta 19°C
        delta_warn, status_warn = self.engine.evaluate_gpu_hotspot(
            edge_temp=65.0, hotspot_temp=84.0
        )
        self.assertEqual(delta_warn, 19.0)
        self.assertEqual(status_warn, "Normal Junction Spread")

        # Severe degradation: edge 65°C, hotspot 90°C -> delta 25°C
        delta_crit, status_crit = self.engine.evaluate_gpu_hotspot(
            edge_temp=65.0, hotspot_temp=90.0
        )
        self.assertEqual(delta_crit, 25.0)
        self.assertEqual(status_crit, "Severe Contact Pressure Loss")

    def test_evaluate_system_accepts_zero_hotspot_delta(self):
        assessment = self.engine.evaluate_system(
            {"cpu": {}, "gpu": {"temperature": 62.0, "hotspot_temperature": 62.0}},
            storage_health=None,
        )
        self.assertEqual(assessment.gpu_hotspot_delta, 0.0)
        self.assertEqual(assessment.gpu_contact_status, "Optimal Die Contact")

    def test_ssd_lifespan_projection(self):
        years, status = self.engine.project_ssd_lifespan(
            wear_percent=5.0, rated_tbw=600.0, daily_write_gb=30.0
        )
        self.assertGreater(years, 40.0)
        self.assertIn("rough estimate", status)

        # 85% wear -> high wear advisory
        years_worn, status_worn = self.engine.project_ssd_lifespan(
            wear_percent=85.0, rated_tbw=600.0, daily_write_gb=30.0
        )
        self.assertLess(years_worn, 10.0)
        self.assertIn("High wear", status_worn)

    def test_ssd_lifespan_uses_write_rate_and_requires_measured_wear(self):
        slow_writes, _ = self.engine.project_ssd_lifespan(
            20.0, rated_tbw=600.0, daily_write_gb=30.0
        )
        heavy_writes, _ = self.engine.project_ssd_lifespan(
            20.0, rated_tbw=600.0, daily_write_gb=90.0
        )
        self.assertGreater(slow_writes, heavy_writes)

        years, status = self.engine.project_ssd_lifespan(None)
        self.assertIsNone(years)
        self.assertIn("SMART wear data required", status)

    def test_ssd_lifespan_bounds_validation(self):
        for bad_wear in (-5.0, 105.0, float("nan"), float("inf")):
            years, status = self.engine.project_ssd_lifespan(bad_wear)
            self.assertIsNone(years)
            self.assertIn("invalid SMART wear", status)

        for bad_tbw in (0.0, -100.0, float("nan")):
            years, status = self.engine.project_ssd_lifespan(10.0, rated_tbw=bad_tbw)
            self.assertIsNone(years)
            self.assertIn("invalid SSD endurance", status)

    def test_thermal_resistance_handles_none_and_non_finite(self):
        self.assertEqual(
            self.engine.calculate_thermal_resistance(None, 100.0), AIO_360_NOMINAL_THETA
        )
        self.assertEqual(
            self.engine.calculate_thermal_resistance(60.0, float("nan")),
            AIO_360_NOMINAL_THETA,
        )

    def test_full_system_synthesis(self):
        metrics = {
            "cpu": {"temperature": 55.0, "power_watts": 135.0, "usage": 65.0},
            "gpu": {"temperature": 58.0, "power_watts": 195.0, "usage": 85.0},
        }
        storage = {
            "model": "Samsung 990 Pro 1TB",
            "wear_percent": 3.0,
            "health_percent": 97.0,
            "tbw_terabytes": 15.2,
            "available": True,
        }
        assessment = self.engine.evaluate_system(metrics, storage)
        self.assertIsInstance(assessment, PredictiveAssessment)
        self.assertGreater(assessment.cooling_efficiency_percent, 80.0)
        self.assertGreater(len(assessment.maintenance_recommendations), 0)
        self.assertIn("generic", assessment.predictive_advisory)

    def test_unavailable_storage_is_not_reported_as_healthy(self):
        assessment = self.engine.evaluate_system(
            {"cpu": {}, "gpu": {}},
            {"available": False, "wear_percent": None, "health_percent": None},
        )
        self.assertIsNone(assessment.ssd_health_percent)
        self.assertIsNone(assessment.ssd_estimated_years_remaining)
        self.assertIn("unavailable", assessment.ssd_wear_status.lower())
        self.assertTrue(
            any(
                "lifespan estimate unavailable" in item
                for item in assessment.maintenance_recommendations
            )
        )
        self.assertNotIn("None years", assessment.predictive_advisory)

    def test_unavailable_projection_never_formats_none_years(self):
        self.engine.project_ssd_lifespan = MagicMock(
            return_value=(None, "invalid projection")
        )
        assessment = self.engine.evaluate_system(
            {"cpu": {}, "gpu": {}},
            {"available": True, "wear_percent": 20.0, "health_percent": 80.0},
        )

        self.assertTrue(
            any(
                "unavailable: invalid projection" in item
                for item in assessment.maintenance_recommendations
            )
        )
        self.assertIn(
            "unavailable (invalid projection)", assessment.predictive_advisory
        )
        self.assertNotIn("None years", assessment.predictive_advisory)
        self.assertIn("unavailable", assessment.predictive_advisory.lower())

    def test_storage_health_sensor(self):
        import sensors.storage_health as storage_health

        payload = {
            "Model": "Mock NVMe SSD",
            "MediaType": "SSD",
            "Wear": 4,
            "Temperature": 38,
            "PowerOnHours": 1200,
            "ReadErrors": 0,
            "WriteErrors": 0,
        }
        with (
            patch.object(storage_health, "_cache", {}),
            patch.object(storage_health.os, "name", "nt"),
            patch.object(
                storage_health, "_query_windows_storage", return_value=payload
            ) as mock_query,
        ):
            sh = get_storage_health("C:", force_refresh=True)
        mock_query.assert_called_once_with("C")
        self.assertEqual(sh["model"], "Mock NVMe SSD")
        self.assertEqual(sh["wear_percent"], 4.0)
        self.assertEqual(sh["health_percent"], 96.0)
        self.assertTrue(sh["available"])

    def test_database_predictive_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test_unit_pred_final.db"
            db = DatabaseManager(db_path=db_path)

            # Test baseline recording
            b_id = db.record_hardware_baseline("cpu", 7, 0.22, 58.0, 0.0, 0.0, 100)
            self.assertGreater(b_id, 0)
            baselines = db.get_hardware_baselines("cpu")
            self.assertEqual(len(baselines), 1)

            # Test event recording
            e_id = db.record_predictive_event(
                "cooling_efficiency", "advisory", 12.0, 45, "Clean top radiator mesh"
            )
            self.assertGreater(e_id, 0)
            events = db.get_recent_predictive_events()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["category"], "cooling_efficiency")


if __name__ == "__main__":
    unittest.main()

