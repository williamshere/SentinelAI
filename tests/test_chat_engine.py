(
    "\ntests/test_chat_engine.py - Unit tests for Sentinel AI 'Ask Sentinel' "
    "Conversational AI Chat.\nValidates system context injection, multi-turn history "
    "tracking, LM Studio / OpenAI payload parsing,\ndynamic model autodiscovery, and "
    "offline heuristic fallback.\n"
)

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import urllib.error
import sys

# Ensure project root is in sys.path (matches the other test modules)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.chat_engine import BASE_SYSTEM_INSTRUCTIONS, ChatEngine, ChatWorker  # noqa: E402


class TestChatEngine(unittest.TestCase):
    def setUp(self):
        self.engine = ChatEngine(
            lm_studio_url="http://127.0.0.1:1234/v1",
            ollama_url="http://127.0.0.1:11434",
            model="gemma-2-9b-it",
            timeout_seconds=5.0,
        )

    def test_system_context_builder(self):
        metrics = {
            "cpu": {
                "usage": 15.5,
                "frequency": 4200.0,
                "temperature": 48.0,
                "power_watts": 65.0,
            },
            "gpu": {
                "name": "Example GPU",
                "usage": 45.0,
                "temperature": 52.0,
                "vram_used": 4 * 1024**3,
                "vram_total": 12 * 1024**3,
                "power_watts": 140.0,
                "clock_mhz": 2400,
                "available": True,
            },
            "ram": {"percent": 42.0, "used": 13.4 * 1024**3, "total": 32 * 1024**3},
            "disk": {"percent": 65.0, "mount": "D:\\"},
        }
        predictive_data = {
            "cooling_efficiency": 96.5,
            "thermal_resistance": 0.215,
            "hotspot_delta": 12.0,
            "ssd_years": 48.0,
        }
        recent_sessions = [
            {
                "game_title": "Overwatch 2",
                "duration_seconds": 1850.7,
                "max_gpu_temp": 64.0,
                "max_cpu_temp": 62.0,
                "max_gpu_power_watts": 210.0,
            }
        ]

        context = self.engine.build_system_context(
            metrics=metrics,
            predictive_data=predictive_data,
            recent_sessions=recent_sessions,
            alerts=[{"severity": None, "message": "Test alert"}],
        )

        self.assertIn("Example GPU", context)
        self.assertIn("unknown, say so", BASE_SYSTEM_INSTRUCTIONS)
        self.assertNotIn("Intel Core i7-12700", context)
        self.assertNotIn("RTX 5070", context)
        self.assertIn("48.0°C", context)
        self.assertIn("96.5%", context)
        self.assertIn("Overwatch 2 (30 mins)", context)
        self.assertIn("Disk (D:\\): 65.0%", context)
        self.assertIn("[INFO] Test alert", context)

    def test_system_context_tolerates_none_and_unavailable_values(self):
        metrics = {
            "cpu": {
                "usage": None,
                "frequency": None,
                "temperature": None,
                "power_watts": None,
            },
            "gpu": {
                "available": True,
                "name": None,
                "usage": None,
                "temperature": None,
                "vram_used": None,
                "vram_total": None,
                "power_watts": None,
                "clock_mhz": None,
            },
            "ram": {"percent": None, "used": None, "total": None},
            "disk": {"percent": None, "mount": None},
        }
        context = self.engine.build_system_context(
            metrics=metrics,
            predictive_data={"thermal_resistance": None, "hotspot_delta": None},
            recent_sessions=[{"game_title": "Test", "duration_seconds": "120.5"}],
        )

        self.assertIn("Cooling assessment unavailable", context)
        self.assertIn("GPU hotspot sensor unavailable", context)
        self.assertIn("Disk (/): 0.0%", context)
        self.assertIn("Test (2 mins)", context)

    def test_multi_turn_history_and_clear(self):
        self.assertEqual(len(self.engine.history), 0)
        self.engine.history.append({"role": "user", "content": "Hello"})
        self.engine.history.append({"role": "assistant", "content": "Hi there"})
        self.assertEqual(len(self.engine.history), 2)

        self.engine.clear_history()
        self.assertEqual(len(self.engine.history), 0)

    def test_configured_hardware_profile_is_included(self):
        with patch(
            "ai.prompts.HARDWARE_PROFILE",
            {
                "cpu": "Example CPU",
                "motherboard": "Example board",
                "cpu_cooler": "",
                "gpu": "",
                "storage": "",
            },
        ):
            context = self.engine.build_system_context(metrics={"cpu": {}, "ram": {}})

        self.assertIn("Example CPU", context)
        self.assertIn("Example board", context)
        self.assertNotIn("RTX 5070", context)

    def test_configured_models_are_used_when_detection_is_placeholder(self):
        from ai.prompts import hardware_profile_lines

        with patch(
            "ai.prompts.HARDWARE_PROFILE",
            {"gpu": "Configured GPU", "storage": "Configured SSD"},
        ):
            lines = hardware_profile_lines(
                {"gpu": {"available": True, "name": ""}},
                {"available": True, "model": "Windows storage device"},
            )

        self.assertIn("- GPU: Configured GPU", lines)
        self.assertIn("- Storage: Configured SSD", lines)

    @patch("ai.chat_engine.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_lm_studio_successful_query(self, mock_urlopen, mock_probe):
        discovery_cm = MagicMock()
        discovery_cm.read.return_value = json.dumps(
            {"data": [{"id": "gemma-2-9b-it"}]}
        ).encode("utf-8")

        mock_response_data = {
            "id": "chatcmpl-test",
            "model": "gemma-2-9b-it",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": (
                            "• Cooler Master Liquid 360 AIO is maintaining 96% "
                            "efficiency.\n• Liquid coolant dissipation is optimal."
                        ),
                    }
                }
            ],
        }
        completion_cm = MagicMock()
        completion_cm.status = 200
        completion_cm.read.return_value = json.dumps(mock_response_data).encode("utf-8")
        mock_urlopen.return_value.__enter__.side_effect = [discovery_cm, completion_cm]

        res = self.engine.ask("How is my cooler doing?", system_context="Context info")
        self.assertTrue(res["success"])
        self.assertIn("LM Studio (gemma-2-9b-it)", res["source"])
        self.assertIn("96% efficiency", res["content"])
        self.assertEqual(len(self.engine.history), 2)

    @patch("ai.chat_engine.is_port_open", return_value=False)
    def test_heuristic_offline_fallback(self, mock_probe):
        # Offline fallback answers must NOT pollute multi-turn LLM history.
        ctx = self.engine.build_system_context(
            metrics={
                "cpu": {"usage": 20.0, "temperature": 55.0},
                "gpu": {
                    "available": True,
                    "name": "Test GPU",
                    "usage": 75.0,
                    "temperature": 68.0,
                },
                "ram": {"percent": 40.0},
                "disk": {"percent": 50.0},
            }
        )
        res = self.engine.ask("What is my GPU status?", system_context=ctx)
        self.assertTrue(res["success"])
        self.assertIn("manufacturer limits", res["content"])
        self.assertIn("Test GPU", res["content"])
        self.assertEqual(res["source"], "Sentinel Core (Built-in Diagnostics)")
        self.assertEqual(len(self.engine.history), 0)

    @patch("ai.chat_engine.is_port_open", return_value=False)
    def test_heuristic_reply_reflects_configured_backend_and_port(self, mock_probe):
        self.engine.backend = "ollama"
        self.engine.ollama_url = "http://example.test:22111"
        self.engine.model = "llama3:8b"
        res = self.engine.ask(
            "Check system stability", system_context="- CPU: 40.0% usage"
        )
        self.assertIn("example.test:22111", res["content"])
        self.assertIn("llama3:8b", res["content"])
        self.assertIn("CPU: 40.0% usage", res["content"])

    @patch("ai.chat_engine.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_ollama_uses_configured_server_without_lm_studio_token(
        self, mock_urlopen, mock_probe
    ):
        self.engine.backend = "ollama"
        self.engine.ollama_url = "http://example.test:22111"
        self.engine.api_key = "lm-only"
        response = mock_urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": "Model answer"}}]}
        ).encode()
        result = self.engine.ask("Hello", "context")
        request = mock_urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url, "http://example.test:22111/v1/chat/completions"
        )
        self.assertIsNone(request.get_header("Authorization"))
        mock_probe.assert_called_once_with("example.test", 22111, timeout=0.2)
        self.assertEqual(result["content"], "Model answer")

    @patch("ai.chat_engine.is_port_open", return_value=True)
    @patch("urllib.request.urlopen")
    def test_auth_failure_is_visible_in_offline_response(
        self, mock_urlopen, mock_probe
    ):
        self.engine.backend = "lm_studio"
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "http://localhost", 401, "Unauthorized", {}, None
        )
        result = self.engine.ask("Hello", "context")
        self.assertIn("authentication", result["content"])
        self.assertIn("Local AI unavailable", result["content"])
        self.assertEqual(len(self.engine.history), 0)

    @patch("ai.chat_engine.is_port_open", return_value=True)
    def test_status_uses_configured_backend_and_address(self, mock_probe):
        self.engine.backend = "ollama"
        self.engine.ollama_url = "http://example.test:22111"
        status = self.engine.get_server_status()
        mock_probe.assert_called_once_with("example.test", 22111, timeout=0.15)
        self.assertEqual(status["active_backend"], "Ollama")

    def test_status_returns_false_on_invalid_url(self):
        self.engine.lm_studio_url = "not-a-valid-url"
        self.engine.ollama_url = "ftp://bad-scheme:11434"
        status = self.engine.get_server_status()
        self.assertFalse(status["lm_studio"])
        self.assertFalse(status["ollama"])
        self.assertEqual(status["active_backend"], "Offline Engine")

    @patch("ai.chat_engine.is_port_open")
    def test_chat_worker_abort_skips_inference_and_emission(self, mock_probe):
        worker = ChatWorker(self.engine, "Hello", "Context")
        received = []
        worker.response_ready.connect(received.append)
        worker.abort()
        worker.run()
        mock_probe.assert_not_called()
        self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main()

