"""
tests/test_ai.py - Unit tests for Sentinel AI intelligence and diagnostic subsystem.
Validates PC health scoring formulas, deterministic rule-based recommendations,
diagnostic prompt generation, and local LLM / heuristic fallback resilience.
"""

import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.analyzer import DiagnosticsWorker, HardwareAnalyzer  # noqa: E402
from ai.health import calculate_health_score  # noqa: E402
from ai.llm import FallbackQThread, FallbackSignal, inference_error, lm_studio_model  # noqa: E402
from ai.prompts import build_telemetry_prompt  # noqa: E402
from ai.recommendations import get_deterministic_recommendations  # noqa: E402


class TestHealthScore(unittest.TestCase):
    def test_health_score_optimal_baseline(self):
        metrics = {
            "cpu": {"usage": 8.0, "temperature": 42.0},
            "ram": {"percent": 15.0},
            "disk": {"percent": 20.0},
            "gpu": {
                "available": True,
                "usage": 10.0,
                "temperature": 45.0,
                "vram_used": 1 * (1024**3),
                "vram_total": 12 * (1024**3),
            },
        }
        res = calculate_health_score(metrics)
        self.assertGreaterEqual(res["total_score"], 90)
        self.assertEqual(res["status"], "Optimal")
        self.assertEqual(res["color"], "#34d399")
        self.assertEqual(res["thermal_score"], 100.0)

    def test_health_score_critical_thermal_throttle(self):
        metrics = {
            "cpu": {"usage": 85.0, "temperature": 94.0},
            "ram": {"percent": 50.0},
            "disk": {"percent": 40.0},
            "gpu": {
                "available": True,
                "usage": 95.0,
                "temperature": 88.0,
                "vram_used": 10 * (1024**3),
                "vram_total": 12 * (1024**3),
            },
        }
        res = calculate_health_score(metrics)
        # With high temperatures, thermal subscore should collapse
        self.assertLess(res["thermal_score"], 40.0)
        self.assertLess(res["total_score"], 65)
        self.assertIn(res["status"], ("Warning", "Critical"))

    def test_health_score_weight_calculation(self):
        metrics = {
            "cpu": {"usage": 20.0, "temperature": 50.0},
            "ram": {"percent": 50.0},
            "disk": {"percent": 50.0},
            "gpu": {
                "available": True,
                "usage": 20.0,
                "temperature": 50.0,
                "vram_used": 4 * (1024**3),
                "vram_total": 12 * (1024**3),
            },
        }
        res = calculate_health_score(metrics)
        expected_raw = (
            0.40 * res["thermal_score"]
            + 0.30 * res["memory_storage_score"]
            + 0.30 * res["headroom_score"]
        )
        self.assertEqual(res["total_score"], int(round(expected_raw)))

    def test_ram_and_disk_curves_are_continuous_at_thresholds(self):
        base = {
            "cpu": {"usage": 0.0, "temperature": 45.0},
            "gpu": {"available": False},
            "disk": {"percent": 0.0},
        }
        ram_60 = calculate_health_score({**base, "ram": {"percent": 60.0}})[
            "memory_storage_score"
        ]
        ram_60_1 = calculate_health_score({**base, "ram": {"percent": 60.1}})[
            "memory_storage_score"
        ]
        self.assertLess(abs(ram_60 - ram_60_1), 0.2)
        ram_100 = calculate_health_score({**base, "ram": {"percent": 100.0}})[
            "memory_storage_score"
        ]
        self.assertAlmostEqual(ram_100, 40.0, places=1)  # 0.6 * 0 + 0.4 * 100

        base_disk = {
            "cpu": {"usage": 0.0, "temperature": 45.0},
            "gpu": {"available": False},
            "ram": {"percent": 0.0},
        }
        disk_75 = calculate_health_score({**base_disk, "disk": {"percent": 75.0}})[
            "memory_storage_score"
        ]
        disk_75_1 = calculate_health_score({**base_disk, "disk": {"percent": 75.1}})[
            "memory_storage_score"
        ]
        self.assertLess(abs(disk_75 - disk_75_1), 0.2)
        disk_100 = calculate_health_score({**base_disk, "disk": {"percent": 100.0}})[
            "memory_storage_score"
        ]
        self.assertAlmostEqual(disk_100, 60.0, places=1)  # 0.6 * 100 + 0.4 * 0

    def test_missing_thermal_sensors_do_not_award_100_or_inflate_score(self):
        metrics = {
            "cpu": {"usage": 90.0, "temperature": 0.0},
            "ram": {"percent": 90.0},
            "disk": {"percent": 90.0},
            "gpu": {"available": False},
        }
        res = calculate_health_score(metrics)
        self.assertIsNone(res["thermal_score"])
        self.assertFalse(res["thermal_complete"])
        # Re-normalized over memory/storage and headroom only, should be low (< 20)
        self.assertLess(res["total_score"], 20)

        # Completely missing metrics must not default to 100
        empty_res = calculate_health_score({})
        self.assertIsNone(empty_res["thermal_score"])
        self.assertIsNone(empty_res["memory_storage_score"])
        self.assertIsNone(empty_res["headroom_score"])
        self.assertEqual(empty_res["total_score"], 0)

    def test_none_and_non_finite_values_are_normalized_safely(self):
        metrics = {
            "cpu": {"usage": None, "temperature": float("nan")},
            "ram": {"percent": float("inf")},
            "disk": {"percent": None},
            "gpu": {
                "available": True,
                "temperature": None,
                "vram_used": None,
                "vram_total": float("nan"),
            },
        }
        res = calculate_health_score(metrics)
        self.assertEqual(res["total_score"], 0)
        self.assertEqual(res["breakdown"]["cpu_temp"], 0.0)


class TestRecommendations(unittest.TestCase):
    def test_nominal_recommendations(self):
        metrics = {
            "cpu": {"usage": 15.0, "temperature": 48.0},
            "ram": {"percent": 35.0},
            "disk": {"percent": 40.0},
            "gpu": {
                "available": True,
                "usage": 25.0,
                "temperature": 52.0,
                "vram_used": 2,
                "vram_total": 12,
            },
        }
        recs = get_deterministic_recommendations(metrics)
        self.assertEqual(len(recs), 1)
        self.assertIn("optimal parameters", recs[0].lower())

    def test_cpu_thermal_recommendations(self):
        metrics = {
            "cpu": {"usage": 80.0, "temperature": 86.0},
            "ram": {"percent": 40.0},
            "disk": {"percent": 40.0},
            "gpu": {"available": False},
        }
        recs = get_deterministic_recommendations(metrics)
        self.assertTrue(any("CPU temperature is high" in r for r in recs))

    def test_estimated_or_unavailable_cpu_temp_skips_thermal_recommendations(self):
        for extra in ({"is_estimated_temp": True}, {"temp_available": False}):
            metrics = {
                "cpu": {"usage": 30.0, "temperature": 95.0, **extra},
                "ram": {"percent": 30.0},
                "disk": {"percent": 30.0},
                "gpu": {"available": False},
            }
            recs = get_deterministic_recommendations(metrics)
            self.assertFalse(any("CPU temperature" in r for r in recs))

    def test_vram_zero_total_does_not_trigger_bogus_vram_warning(self):
        metrics = {
            "cpu": {"usage": 10.0, "temperature": 45.0},
            "ram": {"percent": 30.0},
            "disk": {"percent": 30.0},
            "gpu": {
                "available": True,
                "usage": 98.0,
                "temperature": 60.0,
                "vram_used": 1024,
                "vram_total": 0,
            },
        }
        recs = get_deterministic_recommendations(metrics)
        self.assertFalse(any("GPU memory is near capacity" in r for r in recs))
        self.assertTrue(any("GPU bound workload" in r for r in recs))

    def test_gpu_and_vram_recommendations(self):
        metrics = {
            "cpu": {"usage": 10.0, "temperature": 45.0},
            "ram": {"percent": 40.0},
            "disk": {"percent": 40.0},
            "gpu": {
                "available": True,
                "usage": 98.0,
                "temperature": 84.0,
                "vram_used": 11.5 * (1024**3),
                "vram_total": 12.0 * (1024**3),
            },
        }
        recs = get_deterministic_recommendations(metrics)
        self.assertTrue(any("GPU core temperature is elevated" in r for r in recs))
        self.assertTrue(any("GPU memory is near capacity" in r for r in recs))

    def test_none_and_non_finite_metrics_do_not_crash_recommendations(self):
        metrics = {
            "cpu": {"usage": None, "temperature": float("nan")},
            "ram": {"percent": None},
            "disk": {"percent": float("inf")},
            "gpu": {
                "available": True,
                "temperature": None,
                "usage": None,
                "vram_used": None,
                "vram_total": None,
            },
        }
        recs = get_deterministic_recommendations(metrics)
        self.assertEqual(len(recs), 1)
        self.assertIn("optimal parameters", recs[0].lower())


class TestPromptBuilder(unittest.TestCase):
    def test_build_telemetry_prompt_structure(self):
        metrics = {
            "cpu": {
                "usage": 22.4,
                "frequency": 4700.0,
                "temperature": 49.0,
                "power_watts": 62.0,
                "temp_source": "wmi_thermal_zone",
                "power_source": "rapl",
            },
            "ram": {"percent": 42.0, "used": 14 * (1024**3), "total": 32 * (1024**3)},
            "disk": {"percent": 36.0, "mount": "C:\\"},
            "storage_health": {"available": True, "model": "Samsung 990 Pro"},
            "gpu": {
                "available": True,
                "name": "NVIDIA GeForce RTX 5070",
                "usage": 35.0,
                "temperature": 56.0,
                "clock_mhz": 2475,
                "vram_used": 4.5 * (1024**3),
                "vram_total": 12.0 * (1024**3),
                "power_watts": 130.0,
            },
        }
        health = {
            "total_score": 94,
            "status": "Optimal",
            "thermal_score": 98.0,
            "memory_storage_score": 90.0,
            "headroom_score": 92.0,
        }
        prompt = build_telemetry_prompt(
            metrics=metrics,
            health_score=health,
            alerts=[{"severity": None, "timestamp": "12:00", "message": "Test alert"}],
        )

        self.assertIn("CURRENT SYSTEM TELEMETRY SNAPSHOT", prompt)
        self.assertIn("NVIDIA GeForce RTX 5070", prompt)
        self.assertIn("Composite PC Health Score: 94/100", prompt)
        self.assertIn("49.0°C", prompt)
        self.assertIn("wmi_thermal_zone", prompt)
        self.assertIn("rapl", prompt)
        self.assertIn("Samsung 990 Pro", prompt)
        self.assertIn("[INFO] 12:00: Test alert", prompt)

    def test_build_telemetry_prompt_with_trigger(self):
        metrics = {
            "cpu": {"usage": 96.0},
            "ram": {"percent": 50.0},
            "disk": {"percent": 50.0},
            "gpu": {"available": False},
        }
        prompt = build_telemetry_prompt(
            metrics=metrics, trigger_reason="CPU Critical: 96.0%"
        )
        self.assertIn("TRIGGERING CRITICAL ANOMALY EVENT", prompt)
        self.assertIn("CRITICAL BREACH: CPU Critical: 96.0%", prompt)


class TestLLMHelpers(unittest.TestCase):
    def test_inference_error_detects_urlerror_wrapping_timeout(self):
        err = urllib.error.URLError(TimeoutError("timed out"))
        msg = inference_error("Ollama", err)
        self.assertIn("timed out", msg)

    @patch("urllib.request.urlopen")
    def test_lm_studio_model_rejects_invalid_url_scheme(self, mock_urlopen):
        model = lm_studio_model("file:///etc/passwd", {}, "fallback-model", 3.0)
        self.assertEqual(model, "fallback-model")
        mock_urlopen.assert_not_called()


class TestHardwareAnalyzer(unittest.TestCase):
    @patch("ai.analyzer.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_lm_studio_uses_discovered_model_and_configured_timeout(
        self, mock_urlopen, mock_probe
    ):
        discovery = MagicMock()
        discovery.read.return_value = json.dumps(
            {"data": [{"id": "loaded-model"}]}
        ).encode()
        completion = MagicMock()
        completion.status = 200
        completion.read.return_value = json.dumps(
            {"choices": [{"message": {"content": "Assessment: OK"}}]}
        ).encode()
        mock_urlopen.return_value.__enter__.side_effect = [discovery, completion]
        analyzer = HardwareAnalyzer(
            backend="lm_studio", model="different-model", timeout_seconds=20
        )
        result = analyzer.analyze(metrics={})
        request = mock_urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data)["model"], "loaded-model")
        self.assertEqual(mock_urlopen.call_args.kwargs["timeout"], 20)
        self.assertIn("LM Studio", result["source"])

    @patch("ai.analyzer.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_ollama_inference_success(self, mock_urlopen, mock_probe):
        mock_response = MagicMock()
        mock_response.status = 200
        mock_payload = {
            "response": (
                "OVERALL ASSESSMENT: System healthy.\nROOT-CAUSE HYPOTHESIS: "
                "Baseline.\nRECOMMENDED ACTIONS:\n- Maintain air filters"
            )
        }
        mock_response.read.return_value = json.dumps(mock_payload).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        analyzer = HardwareAnalyzer(backend="ollama")
        metrics = {
            "cpu": {"usage": 15.0},
            "ram": {"percent": 30.0},
            "disk": {"percent": 20.0},
            "gpu": {"available": False},
        }
        res = analyzer.analyze(metrics=metrics)

        self.assertTrue(res["success"])
        self.assertIn("Ollama", res["source"])
        self.assertIn("System healthy", res["assessment"])
        self.assertEqual(res["summary"], "System healthy.")

    @patch("ai.analyzer.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_summary_line_uses_next_line_when_header_ends_with_colon(
        self, mock_urlopen, mock_probe
    ):
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(
            {
                "response": (
                    "1. OVERALL ASSESSMENT:\nSystem OK\n2. "
                    "ROOT-CAUSE HYPOTHESIS:\nNominal."
                )
            }
        ).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        analyzer = HardwareAnalyzer(backend="ollama")
        res = analyzer.analyze(metrics={})
        self.assertEqual(res["summary"], "System OK")

    @patch("ai.analyzer.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_ollama_failure_graceful_fallback(self, mock_urlopen, mock_probe):
        # Simulate network error / Ollama offline
        mock_urlopen.side_effect = urllib.error.URLError("Connection refused")

        analyzer = HardwareAnalyzer()
        metrics = {
            "cpu": {"usage": 85.0, "temperature": 82.0},
            "ram": {"percent": 50.0},
            "disk": {"percent": 40.0},
            "gpu": {"available": False},
        }
        health = {"total_score": 68, "status": "Warning"}
        res = analyzer.analyze(
            metrics=metrics, health_score=health, trigger_reason="CPU High: 85.0%"
        )

        # Must not raise an exception, must return resilient heuristic evaluation
        self.assertTrue(res["success"])
        self.assertEqual(res["source"], "Sentinel Heuristic Engine (Local Fallback)")
        self.assertEqual(res["model"], "Rule-Based")
        self.assertIn("Triggered by CPU High: 85.0%", res["assessment"])
        self.assertIn("Local AI unavailable", res["assessment"])
        self.assertIn("RECOMMENDED ACTIONS:", res["assessment"])

    @patch("urllib.request.urlopen")
    def test_invalid_urls_do_not_call_urlopen(self, mock_urlopen):
        analyzer = HardwareAnalyzer(
            backend="auto",
            lm_studio_url="file:///etc/passwd",
            ollama_url="ftp://example.invalid:11434",
        )
        res = analyzer.analyze(
            metrics={
                "cpu": {"usage": None},
                "gpu": {"usage": None, "temperature": None},
            }
        )
        mock_urlopen.assert_not_called()
        self.assertEqual(res["source"], "Sentinel Heuristic Engine (Local Fallback)")
        self.assertIn("invalid", res["assessment"].lower())

    @patch("ai.analyzer.is_port_open")
    def test_diagnostics_worker_abort_prevents_blocking_and_emission(self, mock_probe):
        worker = DiagnosticsWorker(metrics={})
        received = []
        worker.diagnostics_ready.connect(received.append)
        worker.abort()
        worker.run()
        mock_probe.assert_not_called()
        self.assertEqual(received, [])

    def test_fallback_signal_supports_multiple_callbacks_and_instances(self):
        class Stub(FallbackQThread):
            sig = FallbackSignal(dict)

        a, b = Stub(), Stub()
        calls_a, calls_b = [], []
        a.sig.connect(lambda v: calls_a.append(("cb1", v)))
        a.sig.connect(lambda v: calls_a.append(("cb2", v)))
        b.sig.connect(lambda v: calls_b.append(("b1", v)))

        a.sig.emit(1)
        b.sig.emit(2)
        self.assertEqual(calls_a, [("cb1", 1), ("cb2", 1)])
        self.assertEqual(calls_b, [("b1", 2)])
        self.assertFalse(a.isRunning())
        self.assertTrue(a.wait())


if __name__ == "__main__":
    unittest.main()
