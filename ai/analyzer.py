(
    "\nai/analyzer.py - Local LLM diagnostic analyzer and background QThread "
    "worker.\nConnects to LM Studio (OpenAI-compatible REST API) or local Ollama with "
    "heuristic fallback.\n"
)

from datetime import datetime
import json
import logging
from typing import Callable
import urllib.error
import urllib.request
from .llm import (
    inference_error,
    is_port_open,
    lm_studio_model,
    require_http_url,
    safe_float,
    server_address,
)

logger = logging.getLogger("sentinel.analyzer")

try:
    from PySide6.QtCore import QThread, Signal
except ImportError:
    # Graceful degradation: pure-logic use (tests, scripts) must not hard-require Qt.
    from .llm import FallbackQThread as QThread, FallbackSignal as Signal

try:
    from config import (
        LLM_BACKEND,
        LM_STUDIO_API_KEY,
        LM_STUDIO_URL,
        OLLAMA_MODEL,
        OLLAMA_TIMEOUT_SECONDS,
        OLLAMA_URL,
    )
except ImportError:
    LLM_BACKEND = "auto"
    LM_STUDIO_API_KEY = ""
    LM_STUDIO_URL = "http://localhost:1234/v1"
    OLLAMA_URL = "http://localhost:11434"
    OLLAMA_MODEL = "gemma2:9b"
    OLLAMA_TIMEOUT_SECONDS = 25.0

# Resilient import of prompt templates and recommendations
try:
    from .prompts import SYSTEM_DIAGNOSTIC_PROMPT, build_telemetry_prompt
    from .recommendations import get_deterministic_recommendations
except (ImportError, ValueError):
    try:
        from ai.prompts import SYSTEM_DIAGNOSTIC_PROMPT, build_telemetry_prompt
        from ai.recommendations import get_deterministic_recommendations
    except (ImportError, ModuleNotFoundError):
        try:
            from prompts import SYSTEM_DIAGNOSTIC_PROMPT, build_telemetry_prompt
            from recommendations import get_deterministic_recommendations
        except (ImportError, ModuleNotFoundError):
            SYSTEM_DIAGNOSTIC_PROMPT = (
                "You are Sentinel AI, an expert real-time hardware diagnostics and "
                "system security engine.\n"
                "Analyze the supplied telemetry for the user's computer. Use only "
                "component details explicitly provided in telemetry. If a component "
                "model or limit is unknown, say so and avoid model-specific claims "
                "or unsupported thresholds.\n"
                "\n"
                "Analyze the provided telemetry metrics and produce a concise, "
                "professional diagnostic assessment in the following format:\n"
                "1. OVERALL ASSESSMENT: One sentence summarizing current hardware "
                "stability and threat level.\n"
                "2. ROOT-CAUSE HYPOTHESIS: Specific explanation of any elevated "
                "metrics, thermal behavior, or resource saturation.\n"
                "3. RECOMMENDED ACTIONS: 2-3 prioritized, technical, actionable "
                "remediation steps (e.g. fan curves, background PID termination, "
                "undervolting check, storage pruning).\n"
                "\n"
                "Maintain a direct, highly technical, and concise tone without "
                "conversational fluff.\n"
            )

            def build_telemetry_prompt(
                metrics: dict,
                alerts: list | None = None,
                health_score: dict | None = None,
                trigger_reason: str | None = None,
            ) -> str:
                cpu = metrics.get("cpu") or {}
                ram = metrics.get("ram") or {}
                gpu = metrics.get("gpu") or {}
                disk = metrics.get("disk") or {}
                lines = []
                if trigger_reason:
                    lines.append(
                        f"### 🚨 TRIGGERING CRITICAL ANOMALY "
                        f"EVENT\nCRITICAL BREACH: {trigger_reason}\n"
                    )
                lines.extend(
                    [
                        "### CURRENT SYSTEM TELEMETRY SNAPSHOT",
                        f"- CPU Usage: {safe_float(cpu.get('usage')):.1f}% | "
                        f"Clock: {safe_float(cpu.get('frequency')):.0f} MHz",
                        f"- CPU Temp: {safe_float(cpu.get('temperature')):.1f}°C "
                        f"| Power: {safe_float(cpu.get('power_watts')):.1f} W",
                        f"- Memory (RAM): {safe_float(ram.get('percent')):.1f}% "
                        f"used ({safe_float(ram.get('used')) / (1024**3):.1f} / "
                        f"{safe_float(ram.get('total')) / (1024**3):.1f} GB)",
                        f"- Disk: {safe_float(disk.get('percent')):.1f}% capacity "
                        f"({disk.get('mount') or '/'})",
                    ]
                )
                lines.append(
                    (
                        f"- CPU temperature source: "
                        f"{cpu.get('temp_source') or 'unknown'}; power source: "
                        f"{cpu.get('power_source') or 'unknown'}. Estimates are not "
                        f"measurements."
                    )
                )
                if gpu.get("available"):
                    lines.append(
                        (
                            f"- GPU: {gpu.get('name') or 'NVIDIA GPU'} | Usage: "
                            f"{safe_float(gpu.get('usage')):.0f}% | Temp: "
                            f"{safe_float(gpu.get('temperature')):.0f}°C"
                        )
                    )
                if alerts:
                    lines.append("\n### RECENT ALERTS & ANOMALIES")
                    for a in alerts[:5]:
                        sev = str(a.get("severity") or "info").upper()
                        lines.append(
                            (
                                f"- [{sev}] {a.get('timestamp', '')}: "
                                f"{a.get('message', '')}"
                            )
                        )
                return "\n".join(lines)

            def get_deterministic_recommendations(
                metrics: dict, health_score: dict | None = None
            ) -> list[str]:
                return [
                    (
                        "System operating within optimal parameters. "
                        "All thermal and hardware headrooms are healthy."
                    )
                ]


def _extract_summary(raw_text: str) -> str:
    """Extract a concise one-line summary, handling section headers ending with ':'."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        return ""
    first = lines[0]
    if ":" in first:
        after = first.split(":", 1)[1].strip()
        if after:
            return after
        if len(lines) > 1:
            return lines[1]
    return first


class HardwareAnalyzer:
    (
        "Orchestrates system telemetry analysis using LM Studio, Ollama, or resilient "
        "rule engine."
    )

    def __init__(
        self,
        backend: str = LLM_BACKEND,
        api_key: str = LM_STUDIO_API_KEY,
        lm_studio_url: str = LM_STUDIO_URL,
        ollama_url: str = OLLAMA_URL,
        model: str = OLLAMA_MODEL,
        timeout_seconds: float = OLLAMA_TIMEOUT_SECONDS,
    ):
        self.backend = backend.lower()
        self.api_key = (api_key or "").strip()
        self.lm_studio_url = lm_studio_url.rstrip("/")
        self.ollama_url = ollama_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _build_result(
        *,
        success: bool,
        source: str,
        model: str,
        assessment: str,
        summary: str,
        recommendations: list[str],
        trigger_reason: str | None,
        auto_triggered: bool,
        aborted: bool = False,
    ) -> dict:
        result = {
            "success": success,
            "source": source,
            "model": model,
            "assessment": assessment,
            "summary": summary,
            "recommendations": recommendations,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "trigger_reason": trigger_reason,
            "auto_triggered": auto_triggered,
        }
        if aborted:
            result["aborted"] = True
        return result

    def analyze(
        self,
        metrics: dict,
        alerts: list | None = None,
        health_score: dict | None = None,
        trigger_reason: str | None = None,
        auto_triggered: bool = False,
        abort_check: Callable[[], bool] | None = None,
    ) -> dict:
        prompt = build_telemetry_prompt(
            metrics=metrics,
            alerts=alerts,
            health_score=health_score,
            trigger_reason=trigger_reason,
        )
        recs = get_deterministic_recommendations(metrics, health_score)
        errors = []
        if self.backend not in ("auto", "lm_studio", "ollama"):
            errors.append(
                "Check LLM_BACKEND in config.py; use auto, lm_studio, or ollama."
            )

        def _is_aborted() -> bool:
            return bool(abort_check and abort_check())

        def _aborted() -> dict:
            return self._build_result(
                success=False,
                source="Sentinel Diagnostics (Aborted)",
                model="Cancelled",
                assessment="Diagnostic analysis cancelled.",
                summary="Diagnostic analysis cancelled.",
                recommendations=recs,
                trigger_reason=trigger_reason,
                auto_triggered=auto_triggered,
                aborted=True,
            )

        if _is_aborted():
            return _aborted()

        # 1. Attempt LM Studio (OpenAI-compatible /v1/chat/completions)
        if self.backend in ("auto", "lm_studio"):
            try:
                host, port = server_address(self.lm_studio_url)
                if not is_port_open(host, port, timeout=0.2):
                    raise urllib.error.URLError("server unavailable")
                if _is_aborted():
                    return _aborted()
                url = require_http_url(f"{self.lm_studio_url}/chat/completions")
                _headers = {"Content-Type": "application/json"}
                if self.api_key:
                    _headers["Authorization"] = f"Bearer {self.api_key}"
                model = lm_studio_model(
                    self.lm_studio_url,
                    _headers,
                    self.model or "google/gemma-2-9b",
                    self.timeout_seconds,
                )
                if _is_aborted():
                    return _aborted()
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_DIAGNOSTIC_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 512,
                    "stream": False,
                }
                data_bytes = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=data_bytes,
                    headers=_headers,
                    method="POST",
                )
                with urllib.request.urlopen(  # nosec B310
                    req, timeout=self.timeout_seconds
                ) as response:
                    if response.status == 200:
                        resp_json = json.loads(response.read().decode("utf-8"))
                        raw_text = resp_json["choices"][0]["message"]["content"].strip()
                        model_id = resp_json.get("model") or "LM Studio"
                        if raw_text:
                            return self._build_result(
                                success=True,
                                source=f"LM Studio ({model_id})",
                                model=model_id,
                                assessment=raw_text,
                                summary=_extract_summary(raw_text),
                                recommendations=recs,
                                trigger_reason=trigger_reason,
                                auto_triggered=auto_triggered,
                            )
                raise ValueError("empty response")
            except (
                urllib.error.URLError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
            ) as exc:
                logger.warning("LM Studio diagnostics failed: %s", exc)
                errors.append(inference_error("LM Studio", exc))

        if _is_aborted():
            return _aborted()

        # 2. Attempt Ollama API
        if self.backend in ("auto", "ollama"):
            try:
                host, port = server_address(self.ollama_url)
                if not is_port_open(host, port, timeout=0.2):
                    raise urllib.error.URLError("server unavailable")
                if _is_aborted():
                    return _aborted()
                url = require_http_url(f"{self.ollama_url}/api/generate")
                payload = {
                    "model": self.model,
                    "system": SYSTEM_DIAGNOSTIC_PROMPT,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.2,
                        "num_gpu": 99,
                    },
                }
                data_bytes = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=data_bytes,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(  # nosec B310
                    req, timeout=self.timeout_seconds
                ) as response:
                    if response.status == 200:
                        resp_json = json.loads(response.read().decode("utf-8"))
                        raw_text = (resp_json.get("response") or "").strip()
                        if raw_text:
                            return self._build_result(
                                success=True,
                                source=f"Ollama ({self.model})",
                                model=self.model,
                                assessment=raw_text,
                                summary=_extract_summary(raw_text),
                                recommendations=recs,
                                trigger_reason=trigger_reason,
                                auto_triggered=auto_triggered,
                            )
                raise ValueError("empty response")
            except (
                urllib.error.URLError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
            ) as exc:
                logger.warning("Ollama diagnostics failed: %s", exc)
                errors.append(inference_error("Ollama", exc))

        if _is_aborted():
            return _aborted()

        # 3. Resilient Rule-Engine Fallback
        hs = health_score or {}
        raw_score = hs.get("total_score")
        score_val = (
            int(round(safe_float(raw_score, 100.0))) if raw_score is not None else 100
        )
        status_text = hs.get("status") or "Normal"
        cpu = metrics.get("cpu") or {}
        gpu = metrics.get("gpu") or {}
        cpu_usage = safe_float(cpu.get("usage"))
        gpu_usage = safe_float(gpu.get("usage"))
        gpu_temp = safe_float(gpu.get("temperature"))

        if trigger_reason:
            summary = (
                f"Triggered by {trigger_reason}. System health "
                f"currently {score_val}/100 ({status_text})."
            )
            hypothesis = (
                f"Incident triggered by {trigger_reason}. CPU load at "
                f"{cpu_usage:.1f}%, GPU load at {gpu_usage:.0f}%, GPU temp at "
                f"{gpu_temp:.0f}°C."
            )
        else:
            summary = (
                f"Workstation stability rated {score_val}/100 "
                f"({status_text}). Nominal operations."
            )
            hypothesis = (
                f"Hardware metrics operating within threshold envelopes. "
                f"CPU at {cpu_usage:.1f}%, GPU at {gpu_usage:.0f}%."
            )

        fallback_lines = [
            "Local AI unavailable. " + " ".join(errors),
            f"OVERALL ASSESSMENT: {summary}",
            f"ROOT-CAUSE HYPOTHESIS: {hypothesis}",
            "RECOMMENDED ACTIONS:",
        ]
        for r in recs[:3]:
            fallback_lines.append(f"- {r}")

        return self._build_result(
            success=True,
            source="Sentinel Heuristic Engine (Local Fallback)",
            model="Rule-Based",
            assessment="\n".join(fallback_lines),
            summary=summary,
            recommendations=recs,
            trigger_reason=trigger_reason,
            auto_triggered=auto_triggered,
        )


class DiagnosticsWorker(QThread):
    diagnostics_ready = Signal(dict)

    def __init__(
        self,
        metrics: dict,
        alerts: list | None = None,
        health_score: dict | None = None,
        trigger_reason: str | None = None,
        auto_triggered: bool = False,
    ):
        super().__init__()
        self.metrics = metrics
        self.alerts = alerts or []
        self.health_score = health_score or {}
        self.trigger_reason = trigger_reason
        self.auto_triggered = auto_triggered
        self.analyzer = HardwareAnalyzer()
        self._abort = False

    def abort(self):
        """Request early termination; honored between inference stages."""
        self._abort = True

    def run(self):
        if self._abort:
            return
        result = self.analyzer.analyze(
            metrics=self.metrics,
            alerts=self.alerts,
            health_score=self.health_score,
            trigger_reason=self.trigger_reason,
            auto_triggered=self.auto_triggered,
            abort_check=lambda: self._abort,
        )
        if self._abort:
            return
        self.diagnostics_ready.emit(result)


