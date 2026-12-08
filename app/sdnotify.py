"""Tell systemd the panel is alive, so a hang gets the service restarted.

A crash restarts on its own (Restart=always). A HANG doesn't: a deadlock or a
blocked call leaves the process up, the panel frozen on its last frame, and
systemd none the wiser. With WatchdogSec= in the unit, systemd expects a
"WATCHDOG=1" at least that often and restarts the service when they stop.

The render loop is what pings, because it's the part a person is looking at:
if frames stop, the device is broken whatever else is still running.

Standard library only -- the protocol is one datagram to a Unix socket.
Off systemd (a laptop) NOTIFY_SOCKET is unset and every call does nothing.
"""

import os
import socket
import time

_addr = os.environ.get("NOTIFY_SOCKET")
if _addr and _addr.startswith("@"):
    _addr = "\0" + _addr[1:]   # abstract namespace
_sock = None
_last = 0.0
INTERVAL = 5.0


def _send(msg: str) -> None:
    global _sock
    if not _addr:
        return
    try:
        if _sock is None:
            _sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        _sock.sendto(msg.encode(), _addr)
    except OSError:
        pass


def ready() -> None:
    _send("READY=1")


def alive() -> None:
    """Cheap to call every frame: only actually sends every few seconds."""
    global _last
    now = time.monotonic()
    if now - _last >= INTERVAL:
        _last = now
        _send("WATCHDOG=1")
