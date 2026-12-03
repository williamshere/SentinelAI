"""Helpers shared by the local inference clients."""
import json
import logging
import urllib.error
import urllib.request
from urllib.parse import urlparse

logger = logging.getLogger("sentinel.llm")


def server_address(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid inference server URL: {url}")
    return parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def lm_studio_model(url: str, headers: dict, fallback: str, timeout: float) -> str:
    try:
        request = urllib.request.Request(f"{url}/models", headers=headers)
        with urllib.request.urlopen(request, timeout=min(timeout, 3.0)) as response:
            data = json.loads(response.read().decode("utf-8"))
        models = data.get("data") or data.get("models") or []
        if models:
            return models[0].get("id") or models[0].get("name") or fallback
    except (urllib.error.URLError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        logger.warning("LM Studio model discovery failed: %s", exc)
    return fallback


def inference_error(backend: str, exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return f"{backend} rejected authentication (HTTP {exc.code}); check the server API key."
        if exc.code == 404:
            return f"{backend} returned HTTP 404; check the server URL and installed model."
        return f"{backend} returned HTTP {exc.code}; check the server and model."
    if isinstance(exc, (TimeoutError,)):
        return f"{backend} timed out; check the server and model."
    if isinstance(exc, urllib.error.URLError):
        return f"{backend} is unreachable; check that the server is running at the configured URL."
    return f"{backend} failed to return a valid response; check the server and model."
