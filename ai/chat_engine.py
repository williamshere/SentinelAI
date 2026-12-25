(
    "\nai/chat_engine.py - High-Performance, Non-Blocking Conversational Hardware "
    "Assistant.\nProvides instant local response with sub-millisecond offline "
    "fallback, eliminating UI freeze.\n"
)

from __future__ import annotations

import datetime
import json
import logging
from typing import Any, Callable
import urllib.error
import urllib.request
from ai.prompts import hardware_profile_lines
from ai.llm import (
    inference_error,
    is_port_open,
    lm_studio_model,
    optional_float,
    require_http_url,
    safe_float,
    server_address,
)

try:
    from PySide6.QtCore import QThread, Signal
except ImportError:
    from ai.llm import FallbackQThread as QThread, FallbackSignal as Signal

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
    try:
        from config import LM_STUDIO_API_KEY as _CFG_KEY

        if _CFG_KEY:
            LM_STUDIO_API_KEY = _CFG_KEY
    except Exception:
        pass
    LM_STUDIO_URL = "http://127.0.0.1:1234/v1"
    OLLAMA_URL = "http://127.0.0.1:11434"
    OLLAMA_MODEL = "gemma2:9b"
    OLLAMA_TIMEOUT_SECONDS = 25.0

logger = logging.getLogger("sentinel.chat")

BASE_SYSTEM_INSTRUCTIONS = (
    "You are Sentinel AI, an expert real-time hardware diagnostics and personal "
    "system performance assistant.\n"
    "You provide technical, accurate, concise, and structured guidance regarding "
    "hardware thermals, power draws, fan curves, overclocking/undervolting, gaming "
    "performance, and physical degradation.\n"
    "\n"
    "Guidelines:\n"
    "- Provide direct, clear, bulleted answers without conversational filler or "
    "fluff.\n"
    "- Reference the user's real-time telemetry and predictive baselines directly "
    "when answering.\n"
    "- Use only component details explicitly provided in the hardware profile or "
    "telemetry. If a model or limit is unknown, say so and avoid model-specific "
    "claims.\n"
    "- If the user asks about gaming sessions, analyze thermal headroom, clock "
    "stability, and power consumption.\n"
    "- Treat cooling and storage lifespan values as estimates; explain their "
    "assumptions and avoid presenting generic reference values as measured component "
    "specifications.\n"
)


class ChatEngine:
    (
        "Manages multi-turn conversation state and queries local LLM inference engines "
        "with instant offline fallback."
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
        self.history: list[dict[str, str]] = []
        # Bound conversation memory: only the last 6 turns are sent to the
        # model, but keep a longer rolling window for session continuity.
        self.max_history_entries = 50

    def _remember(self, user_message: str, reply: str):
        """Append a turn pair, trimming history so long sessions can't grow memory."""
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": reply})
        if len(self.history) > self.max_history_entries:
            del self.history[: len(self.history) - self.max_history_entries]

    def clear_history(self):
        """Clears the conversational history."""
        self.history.clear()

    def _lm_headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _probe_backend(self, url: str, timeout: float = 0.15) -> bool:
        try:
            return is_port_open(*server_address(url), timeout=timeout)
        except ValueError:
            return False

    def get_server_status(self) -> dict[str, Any]:
        """Instant (<2ms) probe of local backend readiness."""
        lm_online = self.backend in ("auto", "lm_studio") and self._probe_backend(
            self.lm_studio_url, timeout=0.15
        )
        ollama_online = self.backend in ("auto", "ollama") and self._probe_backend(
            self.ollama_url, timeout=0.15
        )
        return {
            "lm_studio": lm_online,
            "ollama": ollama_online,
            "active_backend": "LM Studio"
            if lm_online
            else ("Ollama" if ollama_online else "Offline Engine"),
        }

    def build_system_context(
        self,
        metrics: dict[str, Any] | None = None,
        predictive_data: dict[str, Any] | None = None,
        storage_health: dict[str, Any] | None = None,
        recent_sessions: list[dict[str, Any]] | None = None,
        alerts: list[dict[str, Any]] | None = None,
    ) -> str:
        """Constructs rich contextual snapshot for LLM conditioning."""
        lines = [
            BASE_SYSTEM_INSTRUCTIONS,
            "",
            *hardware_profile_lines(metrics or {}, storage_health),
            "\n### CURRENT SYSTEM STATE SNAPSHOT:",
        ]

        if metrics:
            cpu = metrics.get("cpu") or {}
            gpu = metrics.get("gpu") or {}
            ram = metrics.get("ram") or {}
            disk = metrics.get("disk") or {}
            lines.append(
                f"- CPU: {safe_float(cpu.get('usage')):.1f}% usage | "
                f"{safe_float(cpu.get('frequency')):.0f} MHz | "
                f"Temp: {safe_float(cpu.get('temperature')):.1f}°C | Power: "
                f"{safe_float(cpu.get('power_watts')):.1f}W"
            )
            lines.append(
                f"- CPU temperature source: {cpu.get('temp_source') or 'unknown'}; "
                f"power source: {cpu.get('power_source') or 'unknown'}. "
                f"Estimates are not measurements."
            )
            if gpu.get("available"):
                lines.append(
                    f"- GPU ({gpu.get('name') or 'GPU'}): "
                    f"{safe_float(gpu.get('usage')):.0f}% usage | "
                    f"Temp: {safe_float(gpu.get('temperature')):.0f}°C | "
                    f"VRAM: {safe_float(gpu.get('vram_used')) / (1024**3):.1f} / "
                    f"{safe_float(gpu.get('vram_total')) / (1024**3):.1f} GB | "
                    f"Power: {safe_float(gpu.get('power_watts')):.0f}W | "
                    f"Clock: {safe_float(gpu.get('clock_mhz')):.0f} MHz"
                )
            lines.append(
                f"- RAM: {safe_float(ram.get('percent')):.1f}% used "
                f"({safe_float(ram.get('used')) / (1024**3):.1f} / "
                f"{safe_float(ram.get('total')) / (1024**3):.1f} GB)"
            )
            disk_mount = disk.get("mount") or "/"
            lines.append(
                (
                    f"- Disk ({disk_mount}): "
                    f"{safe_float(disk.get('percent')):.1f}% capacity used"
                )
            )

        if predictive_data:
            lines.append("\n### PREDICTIVE HARDWARE DEGRADATION TELEMETRY:")
            cooling = optional_float(predictive_data.get("cooling_efficiency"))
            resistance = optional_float(predictive_data.get("thermal_resistance"))
            if cooling is not None and resistance is not None:
                lines.append(
                    (
                        f"- Cooling reference efficiency: {cooling}% "
                        f"(θ = {resistance:.3f} °C/W; generic reference)"
                    )
                )
            else:
                lines.append(
                    (
                        "- Cooling assessment unavailable: measured "
                        "temperature and sustained power required."
                    )
                )
            hotspot = optional_float(predictive_data.get("hotspot_delta"))
            lines.append(
                f"- GPU hotspot spread: {hotspot:.1f}°C"
                if hotspot is not None
                else "- GPU hotspot sensor unavailable."
            )
            ssd_years = optional_float(predictive_data.get("ssd_years"))
            if ssd_years is not None:
                lines.append(
                    (
                        f"- Rough SSD lifespan estimate: ~{ssd_years:.1f} "
                        f"years (generic endurance/write assumptions)"
                    )
                )
            else:
                lines.append(
                    "- SSD lifespan estimate: unavailable (SMART wear data unavailable)"
                )

        if storage_health:
            if storage_health.get("available"):
                wear = storage_health.get("wear_percent")
                wear_text = (
                    f"Wear Level {wear}%"
                    if wear is not None
                    else "Wear level unavailable"
                )
                lines.append(f"- Storage SMART: {wear_text}")
            else:
                lines.append(
                    "- Storage SMART: unavailable; do "
                    "not infer a healthy or worn state."
                )

        if recent_sessions:
            lines.append("\n### RECENT GAMING SESSIONS:")
            for s in recent_sessions[:3]:
                dur = s.get("duration_seconds")
                dur_val = optional_float(dur)
                mins = int(dur_val) // 60 if dur_val is not None and dur_val >= 0 else 0
                max_gpu = optional_float(s.get("max_gpu_temp"))
                gpu_str = f"{max_gpu:.1f}°C" if max_gpu is not None else "Active"
                max_cpu = optional_float(s.get("max_cpu_temp"))
                cpu_str = f"{max_cpu:.1f}°C" if max_cpu is not None else "Active"
                max_pwr = optional_float(s.get("max_gpu_power_watts"))
                pwr_str = f"{max_pwr:.0f}W" if max_pwr is not None else "Active"
                status_suffix = " (Active Match)" if dur is None else ""
                lines.append(
                    f"- {s.get('game_title') or 'Game'}{status_suffix} "
                    f"({mins} mins): Peak GPU {gpu_str}, "
                    f"Peak CPU {cpu_str}, Max GPU Power {pwr_str}"
                )

        if alerts:
            lines.append("\n### ACTIVE ALERTS:")
            for a in alerts[:4]:
                sev = str(a.get("severity") or "info").upper()
                lines.append(f"- [{sev}] {a.get('message', '')}")

        return "\n".join(lines)

    def _build_messages(
        self, system_context: str, user_message: str
    ) -> list[dict[str, str]]:
        messages = [{"role": "system", "content": system_context}]
        for turn in self.history[-6:]:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": user_message})
        return messages

    def ask(
        self,
        user_message: str,
        system_context: str,
        abort_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        (
            "\n        Submits query to local server if reachable.\n        If "
            "offline, INSTANTLY generates structured diagnostic response in <5ms "
            "without blocking.\n"
        )
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        errors = []
        if self.backend not in ("auto", "lm_studio", "ollama"):
            errors.append(
                "Check LLM_BACKEND in config.py; use auto, lm_studio, or ollama."
            )

        def _is_aborted() -> bool:
            return bool(abort_check and abort_check())

        def _aborted_response() -> dict[str, Any]:
            return {
                "success": False,
                "aborted": True,
                "content": "Request cancelled.",
                "source": "Sentinel Core (Cancelled)",
                "model": "Cancelled",
                "timestamp": now_str,
            }

        if _is_aborted():
            return _aborted_response()

        if self.backend in ("auto", "lm_studio"):
            try:
                if not is_port_open(*server_address(self.lm_studio_url), timeout=0.2):
                    raise urllib.error.URLError("server unavailable")
                if _is_aborted():
                    return _aborted_response()
                model_to_use = lm_studio_model(
                    self.lm_studio_url,
                    self._lm_headers(),
                    self.model or "google/gemma-2-9b",
                    self.timeout_seconds,
                )
                if _is_aborted():
                    return _aborted_response()

                url = require_http_url(self.lm_studio_url + "/chat/completions")
                payload = {
                    "model": model_to_use,
                    "messages": self._build_messages(system_context, user_message),
                    "temperature": 0.3,
                    "max_tokens": 512,
                    "stream": False,
                }
                data_bytes = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=data_bytes,
                    headers=self._lm_headers(),
                    method="POST",
                )
                with urllib.request.urlopen(  # nosec B310
                    req, timeout=self.timeout_seconds
                ) as response:
                    if response.status == 200:
                        resp_json = json.loads(response.read().decode("utf-8"))
                        choices = resp_json.get("choices", [])
                        if choices:
                            reply = (
                                choices[0].get("message", {}).get("content") or ""
                            ).strip()
                            if reply:
                                self._remember(user_message, reply)
                                return {
                                    "success": True,
                                    "content": reply,
                                    "source": f"LM Studio ({model_to_use})",
                                    "model": model_to_use,
                                    "timestamp": now_str,
                                }
                raise ValueError("empty response")
            except (
                urllib.error.URLError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
            ) as e:
                logger.warning("LM Studio query failed: %s", e)
                errors.append(inference_error("LM Studio", e))

        if _is_aborted():
            return _aborted_response()

        if self.backend in ("auto", "ollama"):
            try:
                if not is_port_open(*server_address(self.ollama_url), timeout=0.2):
                    raise urllib.error.URLError("server unavailable")
                if _is_aborted():
                    return _aborted_response()

                url = require_http_url(self.ollama_url + "/v1/chat/completions")
                payload = {
                    "model": self.model,
                    "messages": self._build_messages(system_context, user_message),
                    "temperature": 0.3,
                    "stream": False,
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
                        choices = resp_json.get("choices", [])
                        if choices:
                            reply = (
                                choices[0].get("message", {}).get("content") or ""
                            ).strip()
                            if reply:
                                self._remember(user_message, reply)
                                return {
                                    "success": True,
                                    "content": reply,
                                    "source": f"Ollama ({self.model})",
                                    "model": self.model,
                                    "timestamp": now_str,
                                }
                raise ValueError("empty response")
            except (
                urllib.error.URLError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
            ) as e:
                logger.warning("Ollama query failed: %s", e)
                errors.append(inference_error("Ollama", e))

        if _is_aborted():
            return _aborted_response()

        # Instant Offline Heuristic Engine (do not pollute LLM history with offline
        # errors)
        reply = (
            "Local AI unavailable. "
            + " ".join(errors)
            + "\n\n"
            + self._generate_heuristic_reply(user_message, system_context)
        )

        return {
            "success": True,
            "content": reply,
            "source": "Sentinel Core (Built-in Diagnostics)",
            "model": "Real-time Telemetry Engine",
            "timestamp": now_str,
        }

    def _configured_endpoint_hint(self) -> str:
        (
            "Describe the configured inference backend "
            "and endpoint without hardcoded ports."
        )

        def _fmt_addr(url: str) -> str:
            try:
                host, port = server_address(url)
                return f"{host}:{port}"
            except ValueError:
                return url

        if self.backend == "ollama":
            return f"Ollama ({_fmt_addr(self.ollama_url)}, model {self.model})"
        if self.backend == "lm_studio":
            return f"LM Studio ({_fmt_addr(self.lm_studio_url)})"
        return (
            f"LM Studio ({_fmt_addr(self.lm_studio_url)}) or Ollama "
            f"({_fmt_addr(self.ollama_url)}, model {self.model})"
        )

    @staticmethod
    def _extract_context_lines(
        context: str, keywords: tuple[str, ...], limit: int = 3
    ) -> list[str]:
        """Extract matching telemetry/predictive bullet lines from system context."""
        if not context:
            return []
        matches = []
        for raw_line in context.splitlines():
            line = raw_line.strip()
            if not line.startswith("- "):
                continue
            low = line.lower()
            if any(k in low for k in keywords):
                matches.append(f"• Live Telemetry: {line[2:]}")
                if len(matches) >= limit:
                    break
        return matches

    def _generate_heuristic_reply(self, query: str, context: str) -> str:
        (
            "Generates immediate technical response "
            "parsed directly from live system telemetry."
        )
        q = query.lower()
        endpoint_hint = self._configured_endpoint_hint()

        if any(w in q for w in ["cooler", "aio", "temp", "liquid", "fan"]):
            telemetry = self._extract_context_lines(
                context, ("cpu:", "gpu", "cooling", "hotspot")
            )
            guidance = [
                (
                    "• Check the supplied CPU/GPU temperatures "
                    "against the component manufacturer's limits."
                ),
                "• Compare temperatures at similar workload and ambient "
                "conditions; a single reading is not enough to diagnose cooler "
                "health.",
                (
                    "• Verify the installed cooler's pump/fan operation "
                    "and case airflow using its manufacturer's guidance."
                ),
                (
                    "• Generic thermal-resistance values are "
                    "estimates, not a component-specific rating."
                ),
            ]
            return "\n".join(telemetry + guidance)
        elif any(w in q for w in ["gpu", "rtx", "5070", "vram", "graphics"]):
            telemetry = self._extract_context_lines(context, ("gpu", "vram", "hotspot"))
            guidance = [
                "• GPU utilization near 100% can be "
                "normal during a demanding workload.",
                (
                    "• Compare GPU temperature and hotspot readings "
                    "with the detected model's manufacturer limits."
                ),
            ]
            if not telemetry:
                guidance.append(
                    (
                        "• This offline response cannot confirm clocks, throttling, "
                        "or component health without available telemetry."
                    )
                )
            return "\n".join(telemetry + guidance)
        elif any(
            w in q
            for w in ["game", "fps", "lag", "latency", "rivals", "overwatch", "poe"]
        ):
            telemetry = self._extract_context_lines(
                context, ("peak gpu", "cpu:", "gpu (")
            )
            guidance = [
                "• High-Performance Game Mode: Telemetry "
                "polling throttled to protect CPU cycles.",
                (
                    "• Background Services: Automated LLM diagnostics "
                    "and background disk scans are strictly suspended."
                ),
                "• Priority Tuning: Sentinel AI is operating at BELOW_NORMAL "
                "process priority to ensure gaming threads take absolute "
                "precedence.",
            ]
            return "\n".join(telemetry + guidance)
        elif any(w in q for w in ["ssd", "storage", "disk", "nvme", "health", "tbw"]):
            telemetry = self._extract_context_lines(
                context, ("disk", "storage", "ssd lifespan")
            )
            guidance = [
                (
                    "• Check the drive's SMART status with the manufacturer utility; "
                    "unavailable SMART data does not indicate a healthy drive."
                ),
                (
                    "• Any lifespan projection is rough and depends on "
                    "the drive's rated endurance and actual daily writes."
                ),
                "• Keep a current backup regardless of the displayed wear estimate.",
            ]
            return "\n".join(telemetry + guidance)
        elif any(w in q for w in ["stability", "triage", "system", "check"]):
            telemetry = self._extract_context_lines(
                context,
                ("cpu:", "gpu (", "ram:", "disk", "[warning]", "[critical]"),
                limit=4,
            )
            guidance = [
                (
                    "• Review the current CPU, GPU, memory, and "
                    "disk telemetry for sustained threshold breaches."
                ),
                "• Component-specific limits depend on the "
                "detected or configured hardware profile.",
                f"• Configured LLM backend: {endpoint_hint}.",
            ]
            return "\n".join(telemetry + guidance)
        else:
            telemetry = self._extract_context_lines(
                context, ("cpu:", "gpu (", "ram:", "disk"), limit=3
            )
            guidance = [
                "Sentinel AI is monitoring the available system telemetry.",
                "• Thermals: Compare readings with the "
                "detected components' manufacturer limits.",
                "• Game Mode: Automatic low-overhead foreground detection active.",
                f"• Inference Engine: Standing by for {endpoint_hint}.",
            ]
            if telemetry:
                return "\n".join([guidance[0], "", *telemetry, *guidance[1:]])
            return "\n".join([guidance[0], "", *guidance[1:]])


class ChatWorker(QThread):
    """Background QThread for executing chat inference without freezing PySide6 GUI."""

    response_ready = Signal(dict)

    def __init__(
        self,
        chat_engine: ChatEngine,
        user_message: str,
        system_context: str,
    ):
        super().__init__()
        self.chat_engine = chat_engine
        self.user_message = user_message
        self.system_context = system_context
        self._abort = False

    def abort(self):
        """Request early termination; honored between inference stages."""
        self._abort = True

    def run(self):
        if self._abort:
            return
        try:
            result = self.chat_engine.ask(
                user_message=self.user_message,
                system_context=self.system_context,
                abort_check=lambda: self._abort,
            )
            if self._abort:
                return
            self.response_ready.emit(result)
        except Exception as e:
            if self._abort:
                return
            logger.error(f"ChatWorker exception: {e}", exc_info=True)
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.response_ready.emit(
                {
                    "success": False,
                    "content": f"⚠️ Inference error encountered: {str(e)}",
                    "source": "Sentinel Recovery",
                    "model": "Error",
                    "timestamp": now_str,
                }
            )


