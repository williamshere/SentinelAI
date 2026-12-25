"""Persist and validate the LM Studio API token used by SentinelAI."""

from __future__ import annotations

import argparse
import ctypes
import getpass
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


_ALLOWED_URL_SCHEMES = ("http", "https")


def _require_http_url(url: str) -> str:
    """Fail closed unless *url* uses an explicitly allowed scheme."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.hostname:
        raise ValueError(f"Refusing to open URL with disallowed scheme: {url!r}")
    return url


def persist_user_environment(name: str, value: str) -> None:
    """Persist a user environment variable without relying on a shell."""
    if os.name != "nt":
        raise OSError(
            "Persistent user environment variables are only supported on Windows."
        )
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        "Environment",
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(
        0xFFFF,
        0x001A,
        0,
        "Environment",
        0x0002,
        5000,
        ctypes.byref(result),
    )


def verify_lm_studio(token: str, base_url: str) -> tuple[int, str]:
    models_url = _require_http_url(f"{base_url.rstrip('/')}/models")
    request = Request(
        models_url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=5.0) as response:  # nosec B310
        payload = response.read().decode("utf-8", errors="replace")
        return response.status, payload


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Configure the SentinelAI LM Studio token."
    )
    parser.add_argument(
        "token", nargs="?", help="LM Studio token (omitted to prompt securely)"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:1234/v1")
    args = parser.parse_args()

    token = (args.token or getpass.getpass("Enter LM Studio API token: ")).strip()
    if not token:
        print("An LM Studio API token is required.", file=sys.stderr)
        return 1

    try:
        persist_user_environment("LM_STUDIO_API_KEY", token)
        os.environ["LM_STUDIO_API_KEY"] = token
    except OSError as exc:
        print(f"FAIL: could not persist LM_STUDIO_API_KEY: {exc}", file=sys.stderr)
        return 1

    print(
        (
            "Set LM_STUDIO_API_KEY for the current user "
            "(available after opening a new terminal)."
        )
    )
    print(f"Testing LM Studio at {args.base_url.rstrip('/')}/models...")
    try:
        status, payload = verify_lm_studio(token, args.base_url)
        print(f"SUCCESS: LM Studio accepted token ({status})")
        try:
            print(
                "\n".join(json.dumps(json.loads(payload), indent=2).splitlines()[:20])
            )
        except json.JSONDecodeError:
            print("\n".join(payload.splitlines()[:20]))
        return 0
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        if isinstance(exc, HTTPError):
            detail = exc.read().decode("utf-8", errors="replace").strip()
            if detail:
                print(detail, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
