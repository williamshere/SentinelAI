r"""
core/autostart.py - Windows auto-start on boot management for Sentinel AI.
Supports registry integration (HKCU\Software\Microsoft\Windows\CurrentVersion\Run)
with optional --minimized flag to silently launch in the system tray.
"""

import os
import sys
from pathlib import Path

REGISTRY_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "SentinelAI"


def _validate_no_control_chars(value: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Auto-start command contains invalid control characters.")
    return value


def _resolve_launch_parts(
    app_path: str | Path | None = None,
    start_minimized: bool = True,
) -> tuple[list[str], list[str]]:
    """Return (executable_and_target_args, flags) with validated paths."""
    if getattr(sys, "frozen", False):
        exe = _validate_no_control_chars(str(sys.executable))
        flags = ["--minimized"] if start_minimized else []
        return [exe], flags

    raw_target = app_path or (Path(__file__).resolve().parent.parent / "app.py")
    _validate_no_control_chars(str(raw_target))
    target_path = _validate_no_control_chars(str(Path(raw_target).resolve()))

    python_exe = sys.executable
    if os.name == "nt":
        pythonw = Path(python_exe).with_name("pythonw.exe")
        if pythonw.exists():
            python_exe = str(pythonw)
    python_exe = _validate_no_control_chars(str(python_exe))

    flags = ["--minimized"] if start_minimized else []
    return [python_exe, target_path], flags


def _escape_desktop_exec_arg(arg: str) -> str:
    """Quote and escape an argument per freedesktop Desktop Entry Exec spec."""
    _validate_no_control_chars(arg)
    escaped = (
        arg.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
        .replace("%", "%%")
    )
    return f'"{escaped}"'


def _get_launch_command(
    app_path: str | Path | None = None, start_minimized: bool = True
) -> str:
    """Constructs the shell execution command for Sentinel AI startup."""
    args, flags = _resolve_launch_parts(
        app_path=app_path, start_minimized=start_minimized
    )
    quoted = " ".join(f'"{arg}"' for arg in args)
    if flags:
        return f"{quoted} {' '.join(flags)}"
    return quoted


def _get_desktop_exec_command(
    app_path: str | Path | None = None, start_minimized: bool = True
) -> str:
    """Constructs a safely quoted/escaped Exec= value for Linux .desktop files."""
    args, flags = _resolve_launch_parts(
        app_path=app_path, start_minimized=start_minimized
    )
    parts = [_escape_desktop_exec_arg(arg) for arg in args] + flags
    return " ".join(parts)


def is_autostart_enabled() -> bool:
    "Checks whether Sentinel AI is currently registered to launch on Windows startup."
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, REGISTRY_KEY_PATH, 0, winreg.KEY_READ
            ) as key:
                winreg.QueryValueEx(key, APP_NAME)
                return True
        except (FileNotFoundError, OSError):
            return False
        except Exception:
            return False
    else:
        # Linux desktop autostart fallback
        desktop_file = Path.home() / ".config" / "autostart" / f"{APP_NAME}.desktop"
        return desktop_file.exists()


def enable_autostart(
    app_path: str | Path | None = None, start_minimized: bool = True
) -> tuple[bool, str]:
    """
    Registers Sentinel AI in the Windows Startup Registry.
    Returns: (success: bool, message: str)
    """
    if os.name == "nt":
        try:
            cmd = _get_launch_command(
                app_path=app_path, start_minimized=start_minimized
            )
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, REGISTRY_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
                return (
                    True,
                    "Auto-start enabled successfully "
                    "(launches minimized to tray on startup).",
                )
        except PermissionError:
            return False, "Failed to set auto-start: Permission denied."
        except Exception as e:
            return False, f"Failed to set auto-start: {str(e)}"
    else:
        try:
            exec_cmd = _get_desktop_exec_command(
                app_path=app_path, start_minimized=start_minimized
            )
            autostart_dir = Path.home() / ".config" / "autostart"
            autostart_dir.mkdir(parents=True, exist_ok=True)
            desktop_file = autostart_dir / f"{APP_NAME}.desktop"
            desktop_content = f"""[Desktop Entry]
Type=Application
Exec={exec_cmd}
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
Name=Sentinel AI
Comment=Sentinel AI Hardware Telemetry and Security
"""
            desktop_file.write_text(desktop_content, encoding="utf-8")
            return True, "Auto-start desktop entry created successfully."
        except Exception as e:
            return False, f"Failed to enable autostart on Linux: {str(e)}"


def disable_autostart() -> tuple[bool, str]:
    """
    Unregisters Sentinel AI from Windows Startup Registry.
    Returns: (success: bool, message: str)
    """
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, REGISTRY_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, APP_NAME)
                return True, "Auto-start disabled successfully."
        except FileNotFoundError:
            return True, "Auto-start was not enabled."
        except Exception as e:
            return False, f"Failed to remove auto-start: {str(e)}"
    else:
        desktop_file = Path.home() / ".config" / "autostart" / f"{APP_NAME}.desktop"
        if desktop_file.exists():
            try:
                desktop_file.unlink()
                return True, "Auto-start desktop entry removed."
            except Exception as e:
                return False, f"Failed to remove auto-start file: {str(e)}"
        return True, "Auto-start was not enabled."


def toggle_autostart(
    app_path: str | Path | None = None, start_minimized: bool = True
) -> tuple[bool, bool, str]:
    """
    Toggles current auto-start state.
    Returns: (success: bool, is_now_enabled: bool, message: str)
    """
    currently_enabled = is_autostart_enabled()
    if currently_enabled:
        success, msg = disable_autostart()
    else:
        success, msg = enable_autostart(
            app_path=app_path, start_minimized=start_minimized
        )
    is_now_enabled = (not currently_enabled) if success else currently_enabled
    return success, is_now_enabled, msg
