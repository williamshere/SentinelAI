"""
sensors/network.py - Network throughput and byte-counter telemetry.
Note: `upload_speed_bps` and `download_speed_bps` report bytes per second
(kept for backwards compatibility alongside explicit `*_bytes_per_sec` aliases).
"""

import threading
import time

try:
    import psutil
except ImportError:
    psutil = None

_net_lock = threading.Lock()
_last_net_io = None
_last_net_time: float | None = None


def _unavailable_network_info() -> dict:
    return {
        "bytes_sent": 0,
        "bytes_recv": 0,
        "upload_speed_bps": 0.0,
        "download_speed_bps": 0.0,
        "upload_bytes_per_sec": 0.0,
        "download_bytes_per_sec": 0.0,
        "available": False,
    }


def get_network_info() -> dict:
    (
        "Return cumulative byte counters and monotonic-delta upload/download speeds in "
        "bytes/sec."
    )
    global _last_net_io, _last_net_time

    with _net_lock:
        now = time.monotonic()
        try:
            if psutil is None:
                raise RuntimeError("psutil is not installed")

            net_io = psutil.net_io_counters()
            if net_io is None:
                return _unavailable_network_info()

            if _last_net_io is None or _last_net_time is None:
                _last_net_io = net_io
                _last_net_time = now
                return {
                    "bytes_sent": net_io.bytes_sent,
                    "bytes_recv": net_io.bytes_recv,
                    "upload_speed_bps": 0.0,
                    "download_speed_bps": 0.0,
                    "upload_bytes_per_sec": 0.0,
                    "download_bytes_per_sec": 0.0,
                    "available": True,
                }

            dt = now - _last_net_time
            if dt > 0:
                up_speed = max(0.0, (net_io.bytes_sent - _last_net_io.bytes_sent) / dt)
                down_speed = max(
                    0.0, (net_io.bytes_recv - _last_net_io.bytes_recv) / dt
                )
            else:
                up_speed = 0.0
                down_speed = 0.0

            _last_net_io = net_io
            _last_net_time = now

            return {
                "bytes_sent": net_io.bytes_sent,
                "bytes_recv": net_io.bytes_recv,
                "upload_speed_bps": up_speed,
                "download_speed_bps": down_speed,
                "upload_bytes_per_sec": up_speed,
                "download_bytes_per_sec": down_speed,
                "available": True,
            }
        except Exception:
            return _unavailable_network_info()

