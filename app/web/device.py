"""The device itself: first-time setup, time zone, updates, restart, reset.

Kept apart from server.py, which is about what the panel shows. Everything
here is about the box on the wall -- the things a new owner touches once, and
the things someone helping them over the phone asks them to tap.
"""

import ipaddress
import os
import socket
import subprocess
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .. import updater, wifi

HOTSPOT_IP = "10.42.0.1"
# Hosts the control center answers to as itself. Anything else asked of it
# while the setup hotspot is up is a phone's "am I online?" probe, and gets
# sent to the setup page -- that's what makes the page pop up by itself.
_OWN_HOSTS = {HOTSPOT_IP, "sportsbug.local", "sportsbug", "localhost", "127.0.0.1"}

_STARTED = time.time()


def _host_of(request: Request) -> str:
    host = (request.headers.get("host") or "").strip().lower()
    if host.startswith("["):                       # [ipv6]:port
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _own_host(host: str) -> bool:
    """A name or address that can only mean this device: its own names, any
    .local name (mDNS answers only for devices on this network), or a bare IP
    address. A domain an outside page controls is none of these."""
    if not host or host in _OWN_HOSTS or host.endswith(".local"):
        return bool(host)
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class TimeZone(BaseModel):
    tz: str = Field(max_length=64)


class SetupDone(BaseModel):
    done: bool = True


def _under_systemd() -> bool:
    return bool(os.environ.get("INVOCATION_ID"))


def _exit_soon(delay: float = 1.5) -> None:
    """Restart by exiting: systemd starts the service straight back up."""
    def _go():
        time.sleep(delay)
        os._exit(0)
    threading.Thread(target=_go, daemon=True).start()


def current_timezone() -> str:
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        with open("/etc/timezone") as f:
            return f.read().strip() or "UTC"
    except OSError:
        return time.tzname[0] or "UTC"


def _valid_timezone(tz: str) -> bool:
    try:
        import zoneinfo
        return tz in zoneinfo.available_timezones()
    except Exception:  # noqa: BLE001 -- no tz database: can't vouch for it
        return False


def can_set_timezone() -> bool:
    return os.path.exists("/usr/bin/timedatectl") or os.path.exists("/bin/timedatectl")


def set_timezone(tz: str) -> tuple[bool, str]:
    if not _valid_timezone(tz):
        return False, "That isn't a time zone this device knows."
    if not can_set_timezone():
        return False, "Time zones are set on the SportsBug itself."
    try:
        done = subprocess.run(["timedatectl", "set-timezone", tz], capture_output=True,
                              text=True, timeout=20, check=False)
    except (subprocess.SubprocessError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "timedatectl failed").strip()
    # The process caches its zone; re-read /etc/localtime so the clock face
    # changes now rather than at the next restart.
    try:
        time.tzset()
    except AttributeError:
        pass
    return True, tz


def power_health() -> dict:
    """The Pi's own record of under-voltage. A weak or overloaded supply is
    the most common reason a panel misbehaves -- flicker, random restarts, a
    corrupted SD card -- and this is the one place it shows."""
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                             timeout=5, check=False).stdout
        bits = int(out.strip().split("=", 1)[1], 16)
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return {"known": False}
    return {"known": True, "ok": bits == 0,
            "under_voltage_now": bool(bits & 0x1),
            "under_voltage_since_boot": bool(bits & 0x10000),
            "throttled_since_boot": bool(bits & 0x40000),
            "hot_since_boot": bool(bits & 0x80000)}


def cpu_temp() -> float | None:
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def register(app: FastAPI, state, display) -> None:
    """Add the device routes and the captive-portal redirect to `app`."""

    @app.middleware("http")
    async def gatekeeper(request: Request, call_next):
        host = _host_of(request)
        path = request.url.path
        net = state.network or {}
        if net.get("hotspot"):
            # The setup hotspot: any other name a phone asks for is its "am I
            # online?" probe, and is sent to the setup page. Only real use of
            # the page holds the hotspot up -- a phone that remembers SPORTSBUG
            # rejoins it by itself and probes forever, and those probes must
            # not keep the panel off the home network after a power cut.
            if _own_host(host):
                wifi.touch()
            elif not path.startswith(("/api/", "/static/")):
                return RedirectResponse(f"http://{HOTSPOT_IP}/", status_code=302)
        if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/"):
            # Changes only from the control center itself. There's no login,
            # so without this any web page the owner happened to visit could
            # post to http://sportsbug.local/api/device/reset. A custom header
            # can't be sent cross-site without a CORS preflight, which this
            # server never grants; the Host check stops DNS rebinding.
            if not _own_host(host) or request.headers.get("x-sportsbug") != "1":
                return JSONResponse({"detail": "Refused: changes have to come from the SportsBug app."},
                                    status_code=403)
        return await call_next(request)

    @app.get("/api/device")
    def device_info():
        return {
            "setup_done": bool(getattr(state, "setup_done", True)),
            "timezone": current_timezone(),
            "version": updater.version(),
            "update": updater.status(),
            "hostname": socket.gethostname(),
            "uptime": round(time.time() - _STARTED),
            "power": power_health(),
            "temp_c": cpu_temp(),
            "can_restart": _under_systemd(),
            "can_set_timezone": can_set_timezone(),
        }

    @app.post("/api/device/timezone")
    def device_timezone(body: TimeZone):
        ok, detail = set_timezone(body.tz.strip())
        if not ok:
            raise HTTPException(400, detail)
        return {"ok": True, "timezone": detail}

    @app.post("/api/setup/done")
    def setup_done(body: SetupDone):
        state.setup_done = bool(body.done)
        state.persist()
        return {"ok": True, "setup_done": state.setup_done}

    @app.get("/api/update")
    def update_status():
        return updater.status()

    @app.post("/api/update/check")
    def update_check():
        return updater.check(force=True)

    @app.post("/api/update/install")
    def update_install():
        ok, detail = updater.install()
        if not ok:
            raise HTTPException(409, detail)
        return {"ok": True, "detail": detail}

    @app.post("/api/device/restart")
    def device_restart():
        if not _under_systemd():
            raise HTTPException(409, "Restart only works on the SportsBug itself.")
        state.persist()
        _exit_soon()
        return {"ok": True}

    @app.post("/api/device/reset")
    def device_reset():
        """Every setting back to how it shipped. Wi-Fi is kept: wiping it
        would cut off the phone asking, with no way back but the hotspot."""
        if not _under_systemd():
            raise HTTPException(409, "Reset only works on the SportsBug itself.")
        from .. import config
        # Stop anything from saving the old settings back on the way out.
        state.persist = lambda *a, **k: None
        for path in (config.CONFIG_PATH, config.CONFIG_PATH + ".bak", config.LEGACY_CONFIG_PATH):
            try:
                os.remove(path)
            except OSError:
                pass
        _exit_soon()
        return {"ok": True}
