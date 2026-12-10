"""Settings that should survive a restart.

Favorite teams especially -- re-picking them every boot would make the device
annoying to actually live with. Kept as one small JSON file; on the Pi this
becomes the same file the web UI writes, so nothing else needs to change.
"""

import json
import math
import os
import tempfile
import threading

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Version 2 keeps its own file. Version 1 drops every key it doesn't know
# when it saves, so sharing config.json would wipe the v2 wall faces each time
# someone switched back to v1 for a while. v2 READS config.json once, the
# first time it runs, so a switch carries your teams, bets and lifestyle
# screens across -- and never writes to it, so v1 is exactly as you left it.
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.v2.json")
LEGACY_CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")

DEFAULTS = {
    "mode": "mlb",
    # Empty on purpose: AppState reads that as "carry the saved `mode` over",
    # which is what upgrading a single-sport config should do.
    "active_sports": [],
    "schedule_mode": True,
    "schedule_with_live": {"mlb": False, "nfl": False, "cfb": False},
    # Last week's results (yesterday's, for baseball) in the rotation when
    # nothing is live, ahead of this week's schedule. Per sport.
    "recap": {"mlb": False, "nfl": False, "cfb": False},
    # How a not-yet-started game is drawn: "rows" or "matchup".
    "schedule_look": "rows",
    "rotate_seconds": 10.0,
    "brightness": 60,
    "include_finished": False,
    # College is off by default: at the 12px the rank column leaves room for,
    # most college crests read as a coloured blob. Turn it on and judge.
    "show_logos": {"mlb": True, "nfl": True, "cfb": False, "nba": True},
    # Narrow a sport to just your favourite teams' games. Per sport, so the
    # whole NFL slate and only your two baseball teams is a valid setup.
    "favorites_only": {"mlb": False, "nfl": False, "cfb": False},
    "favorites": {"mlb": [], "nfl": [], "cfb": []},
    "alerts_enabled": True,
    "alert_seconds": 8.0,
    "replay_speed": 8.0,
    "broadcast_delay": 0.0,
    "bets": [],
    "parlays": [],
    "fantasy_teams": [],
    "fantasy_players": [],
    "fantasy_styles": {},
    "fantasy_durations": {},
    "bet_styles": {},
    "bet_durations": {},
    # Follow a full-screen parlay-leg alert with the whole ticket, paged.
    "parlay_context": False,
    # "every" or "milestones" -- see bet_events.PACE_KEY.
    "bet_progress_pace": "every",
    "bets_in_rotation": True,
    "parlay_page_seconds": 4.0,
    "parlay_legs_per_page": 4,
    "cfb_filters": [],
    # Lifestyle section: on, the panel rotates these instead of games. Sports
    # polling and alerts keep running underneath either way -- see AppState.
    "lifestyle_mode": False,
    # In lifestyle mode, let a favourite team's score still interrupt. Nothing
    # else sports-related gets through -- see main.py's _alerts_for_mode.
    "lifestyle_alerts": True,
    "clock_enabled": False,
    "clock_style": "segment",
    "clock_seconds": False,
    "clock_show_date": False,
    # Analog only: a digital readout in a window on the lower dial.
    "clock_analog_digital": False,
    # Per screen: {"main": "#RRGGBB", "accent": "#RRGGBB"} and a size percent.
    # White by default -- a colour should be a choice, not something to undo.
    "lifestyle_colors": {},
    "lifestyle_scale": {},
    "weather_enabled": False,
    "weather_show_time": True,
    "weather_show_conditions": True,
    "weather_show_hilo": False,
    "weather_show_sun": True,
    "weather_location": "",
    "weather_units": "f",
    # Geocoded once by /api/weather/location and cached here so a restart
    # doesn't need to re-resolve a place name before the first forecast.
    "weather_lat": None,
    "weather_lon": None,
    "weather_resolved_name": "",
    "message_enabled": False,
    "message_text": "",
    "countdowns": [],
    "faces": [],
    # v2 wall faces. None (rather than []) means "never set up", which is what
    # tells AppState to build them from the v1 lifestyle screens above.
    "wall_faces": None,
    # The wall's settings (app/wall/settings.py). None means "never set", so
    # AppState carries across whatever the older faces above were showing.
    "wall": None,
    # Faces the owner built in the face editor. None means "never set", so the
    # faces of a wall from before clock designs are kept here, switched off.
    "wall_custom": None,
    "wall_rotate_seconds": 15.0,
    # False until the owner finishes the first-time setup in the control
    # center (app/web/static/setup.js). A config saved before this setting
    # existed is from a panel already in use -- see load().
    "setup_done": False,
}

# Every sport the app knows about. College football is scores + favourite-team
# alerts only -- no fantasy or betting -- so it appears here but not in the
# bet/fantasy plumbing. NBA has bets but no fantasy.
SPORTS = ("mlb", "nfl", "cfb", "nba")
# The sports player props can be placed on.
BET_SPORTS = ("mlb", "nfl", "nba")


def _backup_path() -> str:
    # Derived rather than stored, so pointing CONFIG_PATH somewhere else (the
    # selfcheck does) moves the backup with it. web/device.py's factory reset
    # removes this same name.
    return CONFIG_PATH + ".bak"


def _valid(key: str, value) -> bool:
    """Is `value` the same KIND of thing as DEFAULTS[key]?

    A hand-edited file, or one from a much older version, can hold "60" where
    a number belongs or a list where a dict does. AppState.apply() trusts the
    types it's given, so one wrong value used to be enough to stop the panel
    booting -- and systemd restarting it into the same file is a crash loop.
    Rejecting the value costs that one setting its customisation, nothing more.
    """
    default = DEFAULTS[key]
    if value is None:
        return default is None
    if isinstance(default, bool) or isinstance(value, bool):
        # bool is an int subclass: True must not pass for a brightness.
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)) or key in ("weather_lat", "weather_lon"):
        # NaN and inf parse fine from JSON, and a NaN rotate time compares
        # false against everything -- the rotation would simply never move.
        return isinstance(value, (int, float)) and math.isfinite(value)
    if default is None:   # wall_faces / wall: None means "never set up"
        return isinstance(value, dict) if key == "wall" else isinstance(value, list)
    return isinstance(value, type(default))


def _read(path: str):
    """The stored dict at `path`, or None if it's missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
    except (OSError, ValueError):   # ValueError covers JSON and bad UTF-8
        return None
    return stored if isinstance(stored, dict) else None


def load() -> dict:
    data = dict(DEFAULTS)
    data["favorites"] = {s: [] for s in SPORTS}

    # A power cut mid-save can leave a temp file behind. Harmless, but over
    # months of a device being unplugged at the wall they'd pile up.
    try:
        leftovers = [n for n in os.listdir(PROJECT_ROOT)
                     if n.startswith(".config-") and n.endswith(".tmp")]
    except OSError:
        leftovers = []
    for name in leftovers:
        try:
            os.unlink(os.path.join(PROJECT_ROOT, name))
        except OSError:
            pass

    if os.path.exists(CONFIG_PATH) or os.path.exists(_backup_path()):
        stored = _read(CONFIG_PATH)
        if stored is None:
            # The main file is gone or corrupt (an SD card fault, a bad hand
            # edit): the last save that worked beats every setting reverting
            # to how it shipped.
            stored = _read(_backup_path())
            if stored is not None:
                print(f"config: {CONFIG_PATH} unreadable, using the backup", flush=True)
    else:
        stored = _read(LEGACY_CONFIG_PATH)
    if stored is None:
        return data
    # Settings from before first-time setup existed belong to a panel that's
    # already set up; don't send its owner back through the wizard.
    data["setup_done"] = True

    for key, value in stored.items():
        if key not in DEFAULTS:
            continue
        if not _valid(key, value):
            print(f"config: ignoring {key}={value!r:.60} (expected "
                  f"{type(DEFAULTS[key]).__name__})", flush=True)
            continue
        if key == "favorites":
            for sport in SPORTS:
                picks = value.get(sport)
                if isinstance(picks, list):
                    data["favorites"][sport] = [str(a).upper() for a in picks]
        else:
            data[key] = value
    return data


# Saves come from the web server's worker threads and the poller at once.
# Serialised so two never interleave their temp-file/rename/backup steps.
_save_lock = threading.Lock()
# (path, text) of the last successful write. Most saves re-write settings
# that haven't changed; skipping those spares the SD card, which on a device
# meant to run for years is the part that actually wears out.
_last_saved: tuple = (None, None)


def _write(path: str, text: str) -> None:
    """Atomic, durable write -- a truncated config after a power cut would be
    worse than none. fsync before the rename so the new name can never point
    at data still sitting in the page cache; fsync the directory after so the
    rename itself survives the power going."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass   # some filesystems refuse a directory fsync; the rename still happened


def save(data: dict) -> None:
    global _last_saved
    payload = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    with _save_lock:
        # Serialised up front, in memory, so nothing can leave a half-written
        # file. A settings dict being changed by another thread mid-dump
        # raises RuntimeError ("changed size during iteration"); that window
        # is microseconds wide, so trying again is enough.
        text = None
        for _ in range(3):
            try:
                text = json.dumps(payload, indent=2)
                break
            except RuntimeError:
                continue
            except (TypeError, ValueError) as e:
                print(f"config: not saved: {type(e).__name__}: {e}", flush=True)
                return
        if text is None:
            print("config: not saved: settings kept changing mid-save", flush=True)
            return
        if _last_saved == (CONFIG_PATH, text):
            return
        try:
            _write(CONFIG_PATH, text)
            # Only after the main file is safely down: the backup is always a
            # save that completed, never the one that might have been torn.
            _write(_backup_path(), text)
            _last_saved = (CONFIG_PATH, text)
        except OSError as e:
            # A read-only or full filesystem shouldn't take the display down.
            print(f"config: not saved: {e}", flush=True)
