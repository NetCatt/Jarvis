import os
import socket
import threading
import time

_LOCK = threading.Lock()
_STATE = {"at": 0.0, "up": True}


def _probe() -> bool:
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=float(os.getenv("NET_PROBE_SEC", "0.8"))).close()
            return True
        except OSError:
            continue
    return False


def online() -> bool:
    with _LOCK:
        age = time.monotonic() - _STATE["at"]
        if _STATE["at"] and age < (30.0 if _STATE["up"] else 8.0):
            return _STATE["up"]
        _STATE["up"] = _probe()
        _STATE["at"] = time.monotonic()
        return _STATE["up"]


def mark_offline() -> None:
    with _LOCK:
        _STATE["up"] = False
        _STATE["at"] = time.monotonic()
