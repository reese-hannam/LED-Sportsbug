"""Wi-Fi status, scanning, joining, and the fallback hotspot.

The panel is meant to be carried somewhere and plugged in -- a tailgate, a
friend's house -- where the network is one it has never seen. So when it can't
get online it becomes an access point of its own, says so on the panel, and
serves the same control center on that network. You join it from a phone, pick
the real network, and it swaps over.

Everything goes through `nmcli`. Raspberry Pi OS manages Wi-Fi with
NetworkManager, which already knows how to run a DHCP-serving hotspot on one
radio and how to store credentials across reboots -- reimplementing that with
hostapd and dnsmasq would be a lot of moving parts to get the same result.

The single radio in a Pi Zero 2 cannot be a client and an access point at once,
and -- the part that broke joining twice -- it cannot SCAN while it's an access
point either. So the hotspot is strictly a fallback, and a join has to:

  1. drop the hotspot,
  2. RESCAN until the chosen network actually shows up (right after an access
     point comes down the radio's list is empty, and `nmcli device wifi
     connect` fails with "No network with SSID found" -- exactly the error the
     panel kept hitting, looking from a phone like Join did nothing),
  3. connect, and wait for an address,
  4. on failure, bring the hotspot back and RECORD WHY, so the panel and the
     setup page can both say it. The phone doing the joining has been kicked
     off the hotspot by then; the only way it learns anything is from what's
     waiting when it gets back.

While a join is running, the watcher stands aside: seeing "offline and no
hotspot", it would otherwise raise the hotspot in the middle of the join.

Off a Pi -- a laptop, or any machine without nmcli -- every call reports
"unsupported" rather than failing, so the app runs normally in development.
"""

import fcntl
import shutil
import socket
import struct
import subprocess
import threading
import time

HOTSPOT_NAME = "sportsbug-setup"
# The setup network is OPEN. With a password it was a WPA handshake between
# the Pi's Wi-Fi chip and whatever phone or laptop turned up -- and in the
# field both an iPhone and a Mac were refused at that step ("Unable to join
# the network"). An open network has no handshake to fail. It only exists
# while the panel is asking to be set up, and the setup page itself is how
# the home Wi-Fi password gets to the Pi, as with most smart-home gadgets.
HOTSPOT_SSID = "SportsBug Setup"
# Named so phones that saved the old password-protected network don't try
# that saved copy (and its password) against the new open one.
OLD_HOTSPOT_SSIDS = ("SPORTSBUG",)
# Only used if this NetworkManager can't make an open hotspot at all.
FALLBACK_PASSWORD = "scoreboard"
# NetworkManager hands out 10.42.0.1 to itself for a shared connection. Port
# 80: the service listens there too as root (see main.py), and most phones
# open this page by themselves anyway -- see deploy/system/captive-portal.conf.
HOTSPOT_URL = "http://10.42.0.1"

# Long enough not to trip over a slow DHCP lease or a reboot with the router
# still coming up, short enough that you aren't left staring at a dark panel.
GRACE_SECONDS = 45

# After the hotspot drops, how long to keep rescanning for the chosen network.
SCAN_WAIT_SECONDS = 20
# After associating, how long to wait for the network to hand out an address.
ONLINE_WAIT_SECONDS = 20
# How long the outcome of a join stays on the panel and the setup page. Long
# enough to get back onto the hotspot from a phone and read it.
JOIN_REPORT_SECONDS = 600
# Saved networks outrank anything else NetworkManager might autoconnect to --
# in particular the setup hotspot, which must never win a boot.
KNOWN_PRIORITY = "10"

# The hotspot is a dead end if the real network comes back on its own -- and
# after a power cut it always does, but routers take a minute or two longer to
# boot than the panel. So while the hotspot is up with a saved network to go
# back to, it steps aside every few minutes and lets NetworkManager try. Never
# while someone is on it, mid-setup.
RETRY_SECONDS = 300
RETRY_WAIT_SECONDS = 40
# Each retry that finds nothing waits twice as long as the last, up to this.
# A router back from a power cut is caught by the first; a network that's
# gone for good (moved house) costs the hotspot 40 seconds in half an hour.
RETRY_MAX_SECONDS = 1800
# A phone that remembers SPORTSBUG rejoins it by itself and sits there. Past
# this long with nobody using the setup page, retry even with phones joined.
STATION_PATIENCE_SECONDS = 900
# A phone that has touched the setup page in this long counts as "on it" even
# if the radio's client list says otherwise.
ACTIVITY_SECONDS = 240
# How long the panel shows where to find it after joining a network.
JOINED_NOTICE_SECONDS = 300
# known() costs one nmcli call per saved profile, and the answer only changes
# when a join or a forget runs -- both of which clear this cache themselves.
# So the time limit is only a backstop, for a network added some other way.
KNOWN_CACHE_SECONDS = 3600
# Every nmcli run visibly dims the panel on a Pi 3: measured, each one costs a
# handful of slow refresh frames, and the watcher used to make three of them
# every ten seconds -- a dim every ten seconds. So while the network is up the
# watcher reads the link straight from the kernel instead (see _link), which
# starts no process, and asks nmcli again only when that changes -- or this
# often, to catch anything the link alone can't show.
RECHECK_SECONDS = 600

_TIMEOUT = 25

_joining = threading.Event()
_join_lock = threading.Lock()
_last_join: dict | None = None
# The last real scan. An access point can't scan, so while the hotspot is up
# this is what the setup page offers -- captured just before it came up.
_remembered: list = []
_last_activity = 0.0
_retrying = threading.Event()
_hotspot_password: str | None = None
_known_cache: tuple[float, list] = (0.0, [])


def available() -> bool:
    return shutil.which("nmcli") is not None


def _run(args, timeout=_TIMEOUT):
    """(ok, output). Never raises -- a network tool failing is a normal
    condition here, not an exception. Arguments go straight to the process,
    never through a shell, so a password with `$` or quotes arrives intact."""
    if not available():
        return False, "nmcli not installed"
    try:
        done = subprocess.run(["nmcli"] + args, capture_output=True, text=True,
                              timeout=timeout, check=False)
        return done.returncode == 0, (done.stdout or done.stderr).strip()
    except (subprocess.SubprocessError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"


def _fields(args, count):
    """Parse nmcli's terse output, honouring its backslash escaping."""
    ok, out = _run(args)
    if not ok:
        return []
    rows = []
    for line in out.splitlines():
        parts, cur, escaped = [], "", False
        for ch in line:
            if escaped:
                cur += ch
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == ":" and len(parts) < count - 1:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        if len(parts) == count:
            rows.append(parts)
    return rows


_device_name: str | None = None


def _wifi_device() -> str:
    """The Wi-Fi interface's name. Asked once: it doesn't change while running,
    and status() runs every few seconds."""
    global _device_name
    if _device_name is None:
        for dev, typ in _fields(["-t", "-f", "DEVICE,TYPE", "device"], 2):
            if typ == "wifi":
                _device_name = dev
                return dev
        return "wlan0"  # not cached: nmcli may simply not be up yet
    return _device_name


def touch() -> None:
    """Someone is using the setup page: keep the hotspot up for them."""
    global _last_activity
    _last_activity = time.time()


def _hotspot_clients(dev: str) -> int:
    """Phones joined to the hotspot right now. `iw` asks the radio itself;
    the neighbour table is the fallback where it isn't installed."""
    if shutil.which("iw"):
        try:
            out = subprocess.run(["iw", "dev", dev, "station", "dump"], capture_output=True,
                                 text=True, timeout=10, check=False).stdout
            return sum(1 for line in out.splitlines() if line.startswith("Station "))
        except (subprocess.SubprocessError, OSError):
            pass
    try:
        out = subprocess.run(["ip", "neigh", "show", "dev", dev], capture_output=True,
                             text=True, timeout=10, check=False).stdout
        return sum(1 for line in out.splitlines()
                   if line.startswith("10.42.") and "FAILED" not in line)
    except (subprocess.SubprocessError, OSError):
        return 0


def last_join() -> dict | None:
    """The outcome of the most recent join, while it's still worth showing."""
    j = _last_join
    if j and time.time() - j["at"] < JOIN_REPORT_SECONDS:
        return dict(j)
    return None


def _record(ssid: str, ok: bool, detail: str) -> None:
    global _last_join
    _last_join = {"ssid": ssid, "ok": ok, "detail": detail, "at": time.time()}


def status() -> dict:
    """What the panel and the control center both ask.

    `online` means associated with a network AND holding an address -- being
    associated but stuck without DHCP is exactly the state that should still
    raise the setup hotspot. `joining` and `last_join` ride along on every
    report, so the watcher's ten-second refresh can't wipe a failure reason
    before anyone has seen it.
    """
    if not available():
        return {"supported": False, "online": False, "hotspot": False,
                "ssid": None, "ip": None, "joining": False, "last_join": None}

    dev = _wifi_device()
    hotspot = False
    ssid = None
    for name, typ, on_dev, conn_state in _fields(
            ["-t", "-f", "NAME,TYPE,DEVICE,STATE", "connection", "show", "--active"], 4):
        if name == HOTSPOT_NAME:
            hotspot = True
        elif typ == "802-11-wireless" and on_dev == dev and conn_state == "activated":
            # The profile's name isn't the network's: Imager's are called
            # "netplan-wlan0-<network>", and that's not what anyone should see.
            # Only an ACTIVATED one counts: "activating" is a join in progress
            # that may yet fail.
            ssid = _ssid_of(name)

    # Ask the Wi-Fi device itself, never "any device": the first address on
    # the box can be the loopback or a cable, and the panel would then claim
    # to be online -- or tell someone to open 127.0.0.1.
    connected = False
    ip = None
    for key, value in _fields(["-t", "-f", "GENERAL.STATE,IP4.ADDRESS", "device", "show", dev], 2):
        if key == "GENERAL.STATE":
            connected = value.strip().startswith("100")
        elif key.startswith("IP4.ADDRESS") and value and ip is None:
            ip = value.split("/")[0]

    return {"supported": True,
            "online": bool(connected and ssid and ip) and not hotspot,
            "hotspot": hotspot,
            "ssid": ssid,
            "ip": ip,
            "joining": _joining.is_set() or _retrying.is_set(),
            "last_join": last_join(),
            "just_joined": _just_joined()}


def _just_joined() -> dict | None:
    """Right after a join from the setup page, the phone that did it has to
    find the panel again on the new network. The panel shows the way -- until
    the app reaches it (see found()), or JOINED_NOTICE_SECONDS at the most."""
    j = _last_join
    if (j and j.get("ok") and not j.get("found")
            and time.time() - j["at"] < JOINED_NOTICE_SECONDS):
        return {"ssid": j["ssid"], "at": j["at"]}
    return None


def found() -> None:
    """The app reached the panel on the network it just joined. Without this
    the CONNECTED screen stayed up its full five minutes after the phone had
    already found the panel, which looked like it was stuck."""
    j = _last_join
    if j and j.get("ok"):
        j["found"] = True


def _list_networks(rescan: bool) -> list[dict]:
    """Networks the radio can see, strongest first, one entry per SSID."""
    args = ["-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list"]
    rows = _fields(args + ["--rescan", "yes"], 3) if rescan else []
    if not rows:
        # NetworkManager refuses a rescan soon after its own last one, and that
        # refusal fails the whole command. The list it already has is recent,
        # and far better than reporting that nothing is in range.
        rows = _fields(args, 3)
    seen: dict = {}
    for ssid, signal, security in rows:
        if not ssid or ssid == HOTSPOT_SSID or ssid in OLD_HOTSPOT_SSIDS:
            continue
        try:
            strength = int(signal)
        except ValueError:
            strength = 0
        current = seen.get(ssid)
        if current is None or strength > current["signal"]:
            seen[ssid] = {"ssid": ssid, "signal": strength,
                          "secured": bool(security and security != "--"),
                          "security": security or ""}
    return sorted(seen.values(), key=lambda n: -n["signal"])


def scan() -> list[dict]:
    """Nearby networks for the setup page.

    While the hotspot is up the radio can't scan, and what NetworkManager still
    lists from before ages out within minutes -- so the page would slowly empty
    until there was nothing left to tap. It falls back to the scan taken just
    before the hotspot came up.
    """
    global _remembered
    nets = _list_networks(rescan=True)
    if nets:
        _remembered = nets
        return nets
    return list(_remembered) if status()["hotspot"] else nets


def _saved_profiles() -> list[str]:
    """Names of the saved Wi-Fi profiles, the setup hotspot aside."""
    return [name for name, typ in _fields(["-t", "-f", "NAME,TYPE", "connection", "show"], 2)
            if typ == "802-11-wireless" and name != HOTSPOT_NAME]


def _ssid_of(profile: str) -> str:
    """The network a profile joins, or the profile's own name if nmcli won't say."""
    ok, got = _run(["-g", "802-11-wireless.ssid", "connection", "show", "id", profile])
    return got.strip() if ok and got.strip() else profile


def known(fresh: bool = False) -> list[str]:
    """Networks already saved, by network name, so the UI can show what it will rejoin."""
    global _known_cache
    at, cached = _known_cache
    if not fresh and time.time() - at < KNOWN_CACHE_SECONDS:
        return list(cached)
    out = []
    for name in _saved_profiles():
        ssid = _ssid_of(name)
        if ssid not in out:
            out.append(ssid)
    _known_cache = (time.time(), out)
    return list(out)


def _forget_known_cache() -> None:
    global _known_cache
    _known_cache = (0.0, [])


def _profiles_for(ssid: str) -> list[str]:
    """Saved profiles for this SSID, matched on the SSID itself, not the name.

    Profiles are named however they were made -- "Home WiFi", "Home WiFi 1",
    "netplan-wlan0-Home WiFi" from the OS installer -- so the name alone can't
    be trusted to find them.
    """
    return [name for name in _saved_profiles() if _ssid_of(name) == ssid]


def _await_network(ssid: str, timeout: float = SCAN_WAIT_SECONDS) -> dict | None:
    """Rescan until `ssid` is visible, and return what the scan says about
    it -- or None after `timeout`."""
    deadline = time.time() + timeout
    while True:
        net = next((n for n in _list_networks(rescan=True) if n["ssid"] == ssid), None)
        if net is not None:
            return net
        if time.time() >= deadline:
            return None
        time.sleep(2)


def _key_mgmt(security: str) -> str | None:
    """How to sign in to a network the scan describes as `security`, or None
    to leave it to nmcli.

    WPA2 whenever the network offers it, including "WPA2 WPA3" mixed
    networks -- now the default on many routers. Left to itself, nmcli picks
    WPA3 (SAE) on those, the Pi's Wi-Fi chip fails the WPA3 handshake, and
    NetworkManager reports it as "secrets were required": a correct password
    shown as a wrong one. Only a WPA3-only network gets SAE.
    """
    sec = (security or "").upper()
    if "802.1X" in sec or "WEP" in sec:
        return None   # enterprise or WEP: nmcli's own handling, as before
    if "WPA2" in sec or "WPA1" in sec:
        return "wpa-psk"
    if "WPA3" in sec:
        return "sae"
    return "wpa-psk"   # not in the scan (a hidden network): WPA2 is the safe bet


def _wait_online(timeout: float = ONLINE_WAIT_SECONDS) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if status()["online"]:
            return True
        time.sleep(1)
    return status()["online"]


def connect(ssid: str, password: str | None = None) -> tuple[bool, str]:
    """Join a network. Returns (ok, a sentence a person can act on).

    One join at a time, and the watcher stands aside while it runs. The outcome
    is recorded either way -- see last_join().
    """
    with _join_lock:
        _joining.set()
        try:
            ok, detail = _connect(ssid, password)
        finally:
            _joining.clear()
            _forget_known_cache()
        _record(ssid, ok, detail)
        return ok, detail


def _connect(ssid: str, password: str | None) -> tuple[bool, str]:
    dev = _wifi_device()
    stop_hotspot()

    net = _await_network(ssid)
    if net is None and not password:
        start_hotspot()
        return False, f"Couldn't see {ssid} from here — is it in range?"

    existing = _profiles_for(ssid)
    trial = None
    km = None
    if password:
        # A NEW profile, made alongside any saved one rather than in place of
        # it. Deleting the saved one first meant a typo -- or anything else
        # that failed the join -- threw away a network that was working, and
        # left the panel stranded in setup mode at home.
        trial = f"{ssid} (new)"
        _run(["connection", "delete", "id", trial])
        km = _key_mgmt(net["security"] if net else "")
        if km:
            args = ["connection", "add", "type", "wifi", "ifname", dev, "con-name", trial,
                    "ssid", ssid, "wifi-sec.key-mgmt", km, "wifi-sec.psk", password,
                    "connection.autoconnect", "yes",
                    "connection.autoconnect-priority", KNOWN_PRIORITY]
            if net is None:
                args += ["802-11-wireless.hidden", "yes"]   # typed in, not in the scan
            ok, out = _run(args)
            if ok:
                ok, out = _run(["connection", "up", "id", trial], timeout=45)
        else:
            ok, out = _run(["device", "wifi", "connect", ssid, "ifname", dev,
                            "password", password, "name", trial], timeout=45)
    elif existing:
        ok, out = _run(["connection", "up", "id", existing[0]], timeout=45)
    else:
        ok, out = _run(["device", "wifi", "connect", ssid, "ifname", dev], timeout=45)

    if ok and _wait_online():
        if trial:
            # It works: it replaces whatever was saved for this network.
            for name in existing:
                _run(["connection", "delete", "id", name])
            _run(["connection", "modify", "id", trial, "connection.id", ssid])
        # Remembered, and preferred over anything else on every boot from now.
        for name in _profiles_for(ssid):
            _run(["connection", "modify", "id", name, "connection.autoconnect", "yes",
                  "connection.autoconnect-priority", KNOWN_PRIORITY])
        return True, f"Joined {ssid}."

    # It didn't work. A profile with a password that failed would be retried
    # on every boot and fail every time, so the new one goes -- and only it.
    if trial:
        _run(["connection", "delete", "id", trial])
    back = _rejoin_saved()
    if not back:
        start_hotspot()

    lowered = (out or "").lower()
    if ok:
        why = f"Joined {ssid} but it never gave the panel an address."
    elif password and km == "sae":
        # A WPA3-only network. The Pi's Wi-Fi chip can't do the WPA3 handshake,
        # and NetworkManager reports that exactly like a wrong password, so a
        # person would retype a correct one forever. Tell them the real fix.
        why = (f"{ssid} uses WPA3 only, which the panel's Wi-Fi can't join. If the "
               "password is right, turn on WPA2/WPA3 mode on the router, or "
               "Maximize Compatibility on an iPhone hotspot.")
    elif net is None and password:
        why = f"Couldn't see {ssid} from here — is it in range?"
    elif any(w in lowered for w in ("secrets", "password", "802-1x", "psk", "authentication")):
        why = f"The password for {ssid} didn't work."
    elif "no network" in lowered or "not found" in lowered:
        why = f"Couldn't see {ssid} from here — is it in range?"
    else:
        why = f"Couldn't join {ssid}: {out.splitlines()[-1] if out else 'no reason given'}"
    if back:
        why += f" Still connected to {status().get('ssid') or 'the saved network'}."
    return False, why


def _rejoin_saved() -> bool:
    """After a failed join, go back to a network that was already saved and
    working, if one is in range, rather than to setup mode."""
    if not known(fresh=True):
        return False
    _run(["device", "connect", _wifi_device()], timeout=RETRY_WAIT_SECONDS)
    return _wait_online(RETRY_WAIT_SECONDS)


def forget(ssid: str) -> bool:
    """Drop every saved profile for this network, whatever each is called."""
    names = _profiles_for(ssid) or [ssid]
    # Every one is tried, even after a failure -- all() alone would stop early.
    results = [_run(["connection", "delete", "id", name])[0] for name in names]
    _forget_known_cache()
    return all(results)


def start_hotspot() -> tuple[bool, str]:
    global _remembered
    if not available():
        return False, "nmcli not installed"
    if status()["hotspot"]:
        return True, "already up"
    # Look around BEFORE becoming an access point. Once it is one the radio
    # can't scan, and the setup page needs something to offer.
    nets = _list_networks(rescan=True)
    if nets:
        _remembered = nets
    # Built by hand rather than with `nmcli device wifi hotspot`, which always
    # sets a password (see HOTSPOT_SSID for why there isn't one). 2.4 GHz on
    # channel 6, so any phone in any country can see it. Recreated each time
    # so a profile left by an older version -- with a password -- is never
    # the one used.
    global _hotspot_password
    dev = _wifi_device()
    base = ["connection", "add", "type", "wifi", "ifname", dev,
            "con-name", HOTSPOT_NAME, "ssid", HOTSPOT_SSID,
            # Never back BY ITSELF on the next boot: a panel that raised it
            # once would otherwise boot into it forever.
            "connection.autoconnect", "no",
            "802-11-wireless.mode", "ap",
            "ipv4.method", "shared"]
    attempts = [base + ["802-11-wireless.band", "bg", "802-11-wireless.channel", "6",
                        "ipv6.method", "ignore"],
                base]   # an older NetworkManager that refuses one of the extras
    out = ""
    for args in attempts:
        _run(["connection", "delete", HOTSPOT_NAME])
        ok, out = _run(args)
        if ok:
            ok, out = _run(["connection", "up", HOTSPOT_NAME], timeout=45)
        if ok:
            _hotspot_password = None
            print(f"wifi: setup hotspot up -- open network '{HOTSPOT_SSID}'", flush=True)
            return ok, out
        print(f"wifi: open hotspot failed: {out}", flush=True)
    # Last resort: nmcli's own hotspot, which insists on a password. Some
    # devices may refuse it, but a hotspot with a password beats none, and
    # the panel shows whichever password is really in use.
    _run(["connection", "delete", HOTSPOT_NAME])
    ok, out = _run(["device", "wifi", "hotspot", "con-name", HOTSPOT_NAME,
                    "ssid", HOTSPOT_SSID, "password", FALLBACK_PASSWORD], timeout=45)
    if ok:
        _hotspot_password = FALLBACK_PASSWORD
        _run(["connection", "modify", HOTSPOT_NAME, "connection.autoconnect", "no"])
        print(f"wifi: setup hotspot up with password '{FALLBACK_PASSWORD}' (fallback)",
              flush=True)
    else:
        print(f"wifi: setup hotspot could not start: {out}", flush=True)
    return ok, out


def hotspot_password() -> str | None:
    """The setup network's password, or None when it's open (the normal case)."""
    return _hotspot_password


def stop_hotspot() -> bool:
    if not status()["hotspot"]:
        return True
    return _run(["connection", "down", HOTSPOT_NAME])[0]


_retry_delay = RETRY_SECONDS


def _should_retry(hotspot_since: float) -> bool:
    now = time.time()
    if now - hotspot_since < _retry_delay or now - _last_activity < ACTIVITY_SECONDS:
        return False
    if not known():
        return False  # nothing to go back to; the hotspot is the only way forward
    if now - hotspot_since >= STATION_PATIENCE_SECONDS:
        return True
    return _hotspot_clients(_wifi_device()) == 0


def _retry_known(state) -> None:
    """Drop the hotspot and give the saved networks a chance. If none of them
    comes up, the hotspot goes straight back."""
    _retrying.set()
    try:
        stop_hotspot()
        state.set_network({**status(), "known": known()})
        # Ask for the best saved network now rather than waiting for
        # NetworkManager's own autoconnect timer to get round to it.
        _run(["device", "connect", _wifi_device()], timeout=RETRY_WAIT_SECONDS)
        global _retry_delay
        if _wait_online(RETRY_WAIT_SECONDS):
            _retry_delay = RETRY_SECONDS
        else:
            _retry_delay = min(_retry_delay * 2, RETRY_MAX_SECONDS)
            start_hotspot()
    finally:
        _retrying.clear()
    state.set_network({**status(), "known": known()})


def _link(dev: str) -> tuple | None:
    """(operstate, IPv4 address) of the Wi-Fi device, from the kernel, without
    starting a process. None when it can't be read at all."""
    try:
        with open(f"/sys/class/net/{dev}/operstate") as f:
            oper = f.read().strip()
    except OSError:
        return None
    ip = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            packed = fcntl.ioctl(s.fileno(), 0x8915,  # SIOCGIFADDR
                                 struct.pack("256s", dev[:15].encode()))
            ip = socket.inet_ntoa(packed[20:24])
    except OSError:
        pass   # no address yet, or none at all
    return oper, ip


def watch(state, stop_event, grace=GRACE_SECONDS, interval=10.0):
    """Keep `state.network` current, and raise the hotspot when adrift.

    Runs in its own thread. The grace period matters on a cold boot: the radio
    associates several seconds after the app starts, and flipping straight to
    an access point would stop it ever finding the network it already knows.
    """
    if not available():
        state.set_network(status())
        return

    # Repair a hotspot profile saved before autoconnect was switched off.
    # Harmless when the profile doesn't exist.
    _run(["connection", "modify", HOTSPOT_NAME, "connection.autoconnect", "no"])

    # Woke up ON the hotspot with a real network saved: that's the old
    # boot-time autoconnect, not a deliberate rescue. Let NM try the real one.
    if status()["hotspot"] and known():
        stop_hotspot()

    offline_since = None
    hotspot_since = time.time()
    # (link, when, status, last join) from the last full check that found the
    # network up. While the link still reads the same, that status still
    # holds -- unless a join has finished since: one to another network on
    # the same router can come back with the very same address.
    trusted = None
    while not stop_event.is_set():
        link = _link(_wifi_device())
        busy = _joining.is_set() or _retrying.is_set()
        if (trusted and not busy and link is not None and link == trusted[0]
                and time.time() - trusted[1] < RECHECK_SECONDS and trusted[3] is _last_join):
            current = {**trusted[2], "joining": False, "last_join": last_join(),
                       "just_joined": _just_joined()}
        else:
            current = status()
            trusted = ((link, time.time(), current, _last_join)
                       if current["online"] and link is not None else None)
        # `known` rides along so the control center can render the whole Wi-Fi
        # panel from the state snapshot it already polls.
        state.set_network({**current, "known": known()})

        if _joining.is_set():
            # A join owns the radio. It has dropped the hotspot on purpose, and
            # raising it again now -- "offline, no hotspot, past the grace" --
            # would abort the join halfway. The join restores it on failure.
            offline_since = None
        elif current["online"]:
            offline_since = None
            global _retry_delay
            _retry_delay = RETRY_SECONDS
        elif current["hotspot"]:
            offline_since = None
            if _should_retry(hotspot_since):
                _retry_known(state)
                hotspot_since = time.time()
        elif not current["hotspot"]:
            now = time.time()
            offline_since = offline_since or now
            if now - offline_since >= grace:
                start_hotspot()
                state.set_network({**status(), "known": known()})
                offline_since = None
                hotspot_since = time.time()

        # Faster while a join is running, so the page can show its progress.
        stop_event.wait(2.0 if _joining.is_set() else interval)
