"""Helpers shared by the local inference clients."""

import json
import logging
import math
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

logger = logging.getLogger("sentinel.llm")


def optional_float(value) -> float | None:
    """Convert value to a finite float, or return None if missing/non-finite."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def safe_float(value, default: float = 0.0) -> float:
    """Convert value to a finite float, falling back to default."""
    num = optional_float(value)
    return default if num is None else num


def is_port_open(host: str, port: int, timeout: float = 0.2) -> bool:
    "Instant socket test (<1ms) to verify if an inference server is actually running."
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


class _BoundFallbackSignal:
    """Per-instance callback list for headless Signal fallback."""

    def __init__(self):
        self._callbacks = []

    def connect(self, fn):
        if fn not in self._callbacks:
            self._callbacks.append(fn)

    def disconnect(self, fn=None):
        if fn is None:
            self._callbacks.clear()
        elif fn in self._callbacks:
            self._callbacks.remove(fn)

    def emit(self, *args):
        for fn in list(self._callbacks):
            fn(*args)


class _FallbackSignalDescriptor:
    """Descriptor emulating PySide6 Signal when Qt is unavailable."""

    def __init__(self, *args, **kwargs):
        self._attr = None
        self._direct = _BoundFallbackSignal()

    def __set_name__(self, owner, name):
        self._attr = f"_dummy_signal_{name}"

    def __get__(self, instance, owner):
        if instance is None:
            return self
        attr = self._attr or f"_dummy_signal_{id(self)}"
        bound = instance.__dict__.get(attr)
        if bound is None:
            bound = _BoundFallbackSignal()
            instance.__dict__[attr] = bound
        return bound

    def connect(self, fn):
        self._direct.connect(fn)

    def disconnect(self, fn=None):
        self._direct.disconnect(fn)

    def emit(self, *args):
        self._direct.emit(*args)


def FallbackSignal(*args, **kwargs):
    """Create a headless Signal stub when PySide6 is not installed."""
    return _FallbackSignalDescriptor(*args, **kwargs)


class FallbackQThread:
    """Minimal QThread stub for non-Qt test and script environments."""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def isRunning(self):
        return False

    def wait(self, *args, **kwargs):
        return True


def server_address(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid inference server URL: {url}")
    return parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


_ALLOWED_URL_SCHEMES = ("http", "https")


def require_http_url(url: str) -> str:
    """Fail closed unless *url* uses an explicitly allowed scheme.

    Call with the exact URL passed to ``urllib.request.urlopen`` so only
    http(s) inference endpoints can be opened (bandit B310).
    """
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.hostname:
        raise ValueError(f"Refusing to open URL with disallowed scheme: {url!r}")
    return url


def lm_studio_model(url: str, headers: dict, fallback: str, timeout: float) -> str:
    try:
        clean_url = url.rstrip("/")
        server_address(clean_url)
        models_url = require_http_url(f"{clean_url}/models")
        request = urllib.request.Request(models_url, headers=headers)
        with urllib.request.urlopen(  # nosec B310
            request, timeout=min(timeout, 3.0)
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
        models = data.get("data") or data.get("models") or []
        if models:
            return models[0].get("id") or models[0].get("name") or fallback
    except (
        urllib.error.URLError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ) as exc:
        logger.warning("LM Studio model discovery failed: %s", exc)
    return fallback


def inference_error(backend: str, exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return (
                f"{backend} rejected authentication (HTTP "
                f"{exc.code}); check the server API key."
            )
        if exc.code == 404:
            return (
                f"{backend} returned HTTP 404; check "
                f"the server URL and installed model."
            )
        return f"{backend} returned HTTP {exc.code}; check the server and model."
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
    ):
        return f"{backend} timed out; check the server and model."
    if isinstance(exc, urllib.error.URLError):
        return (
            f"{backend} is unreachable; check that the "
            f"server is running at the configured URL."
        )
    if isinstance(exc, ValueError) and "Invalid inference server URL" in str(exc):
        return f"{backend} server URL is invalid; check the configured URL."
    return f"{backend} failed to return a valid response; check the server and model."
