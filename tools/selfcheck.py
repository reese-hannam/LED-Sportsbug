"""Everything that should be true about a healthy build, checked in one go.

    .venv/bin/python tools/selfcheck.py
    .venv/bin/python tools/selfcheck.py --quick     # skip the render sweep

Run it after changing anything, and once on the Pi after deploying -- it is
the same checks in both places, which is the point. Exits non-zero on failure
so it can gate a deploy.

What it covers, and why each one exists:

  SETTINGS    Three lists name every setting -- config.DEFAULTS, persist() and
              apply(). They're maintained by hand, and a setting missing from
              persist() doesn't error, it just silently forgets itself on the
              next restart. This turns that into a loud failure.
  CONFIG      A full round-trip, plus hostile values, because config.json is a
              file a person can edit.
  RENDER      Every lifestyle screen in every combination, drawn against a
              canvas that refuses to be written outside 128x64. Catches the
              layout regressions that are invisible until something is clipped
              on real hardware.
  BUDGET      Frame timings. A Pi Zero is roughly 10-20x slower than a laptop
              at Python, so anything close to the 33ms budget here is over it
              there.
  ASSETS      The fonts and logos the panel expects to find on disk.
  CONTAINMENT A renderer or thread that raises is skipped or restarted, not
              fatal -- the device runs unattended for months.
"""

import argparse
import itertools
import os
import re
import sys
import time
import datetime
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Deliberately NOT forcing MATRIX_EMULATE: on the Pi this should exercise the
# real bindings, which is half the point of being able to run it there.

from app import config                                              # noqa: E402
from app.matrix import WIDTH, HEIGHT, FONT_DIR, EMULATE, describe   # noqa: E402
from app.state import AppState                                      # noqa: E402
from app.render import (lifestyle_clock as clock, lifestyle_weather as wx,   # noqa: E402
                        lifestyle_message as msg, lifestyle_countdown as cd,
                        lifestyle_faces as faces, bigtext)
from app.render.lifestyle_theme import (Theme, SCREENS, MIN_SCALE,   # noqa: E402
                                        MAX_SCALE, to_rgb)

FAILURES: list[str] = []
CHECKS = 0


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(f"{name}: {detail}")
    return ok


def section(title):
    print(f"\n\033[1m{title}\033[0m")


# -- settings ---------------------------------------------------------------

def check_settings():
    section("SETTINGS")
    src = open(_repo("app/state.py")).read()
    persist_block = src.split("def persist(self)")[1].split("def apply(self")[0]
    persisted = set(re.findall(r'"([a-z_]+)":', persist_block))

    state = AppState()
    persisted |= set(state.bets.to_json()) | set(state.fantasy.to_json())
    defaults = set(config.DEFAULTS)

    lost = sorted(defaults - persisted)
    dropped = sorted(persisted - defaults)
    check("settings/persisted", not lost,
          f"in DEFAULTS but never written by persist(), so they reset on restart: {lost}")
    check("settings/known", not dropped,
          f"persist() writes keys config.save() will drop: {dropped}")
    print(f"  {len(defaults)} settings, all persisted and all known to config")

    a = AppState()
    a.apply({"parlay_legs_per_page": 3})
    b = AppState()
    b.apply({"parlay_legs_per_page": 7})
    check("settings/legs per parlay screen saved, junk refused",
          a.parlay_legs_per_page == 3 and b.parlay_legs_per_page == 4
          and a.snapshot()["parlay_legs_per_page"] == 3,
          (a.parlay_legs_per_page, b.parlay_legs_per_page))


def _repo(rel):
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), rel)


# -- config -----------------------------------------------------------------

def check_config():
    section("CONFIG")
    # The REAL save/load path, pointed at a scratch file: persist() writes it,
    # config.load() reads it, apply() restores it. Reconstructing the payload
    # by hand instead would test a copy of the code rather than the code, and
    # would miss exactly the drift this is here to catch.
    import tempfile
    scratch = tempfile.mkdtemp(prefix="sportsbug-check-")
    real_path, real_root = config.CONFIG_PATH, config.PROJECT_ROOT
    real_legacy = config.LEGACY_CONFIG_PATH
    config.CONFIG_PATH = os.path.join(scratch, "config.v2.json")
    config.LEGACY_CONFIG_PATH = os.path.join(scratch, "config.json")
    config.PROJECT_ROOT = scratch
    try:
        state = AppState()
        state.lifestyle_colors["clock"] = {"main": "#FF3232", "accent": "#123456"}
        state.lifestyle_scale["weather"] = 65
        state.clock_show_date = True
        state.clock_analog_digital = True
        state.weather_show_sun = False
        state.weather_show_hilo = True
        state.message_text = "ROUND TRIP"
        state.message_enabled = True
        state.lifestyle_mode = True
        state.clock_style = "analog"
        state.add_countdown("Kickoff", "2027-01-01T12:00:00")
        state.add_face("F", "quad", [{"kind": "time"}] * 4)
        state.toggle_favorite("mlb", "CLE")
        state.persist()

        restored = AppState()
        restored.apply(config.load())
        keys = [k for k in config.DEFAULTS
                if hasattr(state, k) and not isinstance(getattr(state, k),
                                                        (type(state.bets), type(state.fantasy)))]
        diff = {k: (getattr(state, k), getattr(restored, k)) for k in keys
                if getattr(state, k) != getattr(restored, k)}
        check("config/round-trip", not diff, f"changed on the way through: {diff}")
        check("config/favourites survive", restored.favorites["mlb"] == ["CLE"],
              restored.favorites)
    finally:
        config.CONFIG_PATH, config.PROJECT_ROOT = real_path, real_root
        config.LEGACY_CONFIG_PATH = real_legacy
        for name in os.listdir(scratch):
            os.unlink(os.path.join(scratch, name))
        os.rmdir(scratch)

    hostile = AppState()
    hostile.apply({
        "lifestyle_colors": {"clock": {"main": "nonsense", "accent": "#0F0"},
                             "bogus": {"main": "#fff"}},
        "lifestyle_scale": {"clock": 5000, "weather": "abc"},
        "clock_style": "not-a-style",
        "countdowns": [{"id": "x", "label": "bad", "target_iso": "nope"}, "junk"],
        "faces": [{"layout": "nope"}, {"layout": "quad", "slots": "junk"}],
    })
    check("config/bad colour", hostile.lifestyle_colors["clock"]["main"] == "#FFFFFF",
          hostile.lifestyle_colors["clock"]["main"])
    check("config/short hex", hostile.lifestyle_colors["clock"]["accent"] == "#00FF00",
          hostile.lifestyle_colors["clock"]["accent"])
    check("config/scale clamp", hostile.lifestyle_scale["clock"] == MAX_SCALE,
          hostile.lifestyle_scale["clock"])
    check("config/bad style", hostile.clock_style in clock.STYLES, hostile.clock_style)
    check("config/bad countdown", hostile.countdowns == [], hostile.countdowns)
    check("config/bad face", len(hostile.faces) == 1 and
          len(hostile.faces[0]["slots"]) == 4, hostile.faces)
    print("  round-trips cleanly; hand-edited rubbish falls back instead of crashing")
    check_config_damage()


def check_config_damage():
    """What a power cut, a failing SD card or a bad hand edit leaves behind
    must cost settings, never the boot -- systemd would restart straight back
    into the same file."""
    import contextlib
    import io
    import json
    import tempfile
    scratch = tempfile.mkdtemp(prefix="sportsbug-check-")
    real = config.CONFIG_PATH, config.PROJECT_ROOT, config.LEGACY_CONFIG_PATH
    config.CONFIG_PATH = os.path.join(scratch, "config.v2.json")
    config.LEGACY_CONFIG_PATH = os.path.join(scratch, "config.json")
    config.PROJECT_ROOT = scratch
    try:
        state = AppState()
        state.toggle_favorite("nfl", "CLE")      # persists: main file + backup
        check("config/backup written", os.path.exists(config.CONFIG_PATH + ".bak"),
              "no last-known-good copy after a successful save")

        with open(config.CONFIG_PATH, "w") as f:
            f.write('{"favorites": {"nfl": ["PI')   # torn mid-write
        with contextlib.redirect_stdout(io.StringIO()):   # it says so, rightly
            restored = config.load()
        check("config/corrupt file falls back to the backup",
              restored["favorites"]["nfl"] == ["CLE"], restored["favorites"])

        os.unlink(config.CONFIG_PATH + ".bak")
        check("config/corrupt file and no backup boots on defaults",
              config.load()["brightness"] == config.DEFAULTS["brightness"], "")

        open(os.path.join(scratch, ".config-dead.tmp"), "w").close()
        with open(config.CONFIG_PATH, "w") as f:
            json.dump({"brightness": "60", "rotate_seconds": float("nan"),
                       "favorites": ["CLE"], "faces": 5, "wall_faces": {"x": 1},
                       "alerts_enabled": "yes", "weather_lat": "41",
                       "lifestyle_colors": [1], "active_sports": "nfl"}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            data = config.load()
        wrong = {k: data[k] for k in ("brightness", "rotate_seconds", "faces",
                                      "alerts_enabled", "weather_lat", "lifestyle_colors",
                                      "active_sports")
                 if data[k] != config.DEFAULTS[k]}
        check("config/wrong types fall back to defaults", not wrong, wrong)
        check("config/stale temp files swept",
              not os.path.exists(os.path.join(scratch, ".config-dead.tmp")), "")
        try:
            hostile = AppState()
            with contextlib.redirect_stdout(io.StringIO()):
                hostile.apply(data)
            hostile.apply({"brightness": 900, "rotate_seconds": 0, "alert_seconds": -4,
                           "mode": "nba", "favorites": {"nfl": "CLE"},
                           "bet_styles": [1], "wall_faces": [{"widgets": 7},
                                                             {"widgets": [{"kind": ["x"]}]}],
                           "faces": [{"layout": ["quad"]}]})
            ok = (hostile.brightness == 100 and hostile.rotate_seconds == 2.0
                  and hostile.mode in config.SPORTS)
            check("config/out-of-range values clamped", ok,
                  (hostile.brightness, hostile.rotate_seconds, hostile.mode))
        except Exception as e:  # noqa: BLE001 -- reported as a failure
            check("config/hostile values don't stop boot", False, f"{type(e).__name__}: {e}")
    finally:
        config.CONFIG_PATH, config.PROJECT_ROOT, config.LEGACY_CONFIG_PATH = real
        for name in os.listdir(scratch):
            os.unlink(os.path.join(scratch, name))
        os.rmdir(scratch)
    print("  torn file -> backup; wrong types and out-of-range values -> defaults")


# -- containment ------------------------------------------------------------

def check_containment():
    """A crash anywhere the panel can't see must not leave it dark or frozen:
    the render loop skips what failed, and the threads restart themselves."""
    section("CONTAINMENT")
    import contextlib
    import io
    import threading
    from unittest import mock

    from app import main as m
    from app.alerts import Alert, AlertQueue
    from app.sources.base import FINAL, Game, Team

    quiet = contextlib.redirect_stdout(io.StringIO())

    # The poller and web server run under _supervise: one that raises comes back.
    stop, runs = threading.Event(), []

    def flaky():
        runs.append(1)
        if len(runs) >= 3:
            stop.set()
        raise RuntimeError("feed returned nonsense")

    with quiet, contextlib.redirect_stderr(io.StringIO()), \
            mock.patch.object(stop, "wait", lambda t=None: stop.is_set()):
        m._supervise("test", flaky, stop)
    check("contain/a crashed thread is restarted", len(runs) == 3, f"ran {len(runs)} times")

    stop2, exits = threading.Event(), []

    def exits_like_uvicorn():
        exits.append(1)
        if len(exits) >= 2:
            stop2.set()
        raise SystemExit(1)

    with quiet, contextlib.redirect_stderr(io.StringIO()), \
            mock.patch.object(stop2, "wait", lambda t=None: stop2.is_set()):
        m._supervise("test", exits_like_uvicorn, stop2)
    check("contain/sys.exit in a thread is restarted too", len(exits) == 2, f"{len(exits)}")

    # The render loop's error report is throttled, not one stack per frame.
    out = io.StringIO()
    throttle = m._Throttle(30.0)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        for _ in range(90):   # three seconds of a screen failing every frame
            try:
                raise ValueError("bad")
            except ValueError:
                throttle.report("render failed")
    check("contain/errors are rate limited", out.getvalue().count("render failed") == 1,
          out.getvalue()[:120])

    # And what failed is skipped: the rotation moves on, a pin lets go, a
    # broken alert card is dropped.
    st, display, queue = AppState(), {}, AlertQueue()
    m._skip_failed(st, display, queue, ("game:1", "game", None), None)
    check("contain/a failing screen is advanced past", display.get("advance") is True, display)
    st.pinned_id = "7"
    m._skip_failed(st, {}, queue, ("game:7", "game", None), None)
    check("contain/a failing pinned game is unpinned", st.pinned_id is None, st.pinned_id)
    queue.push(Game("g", "nfl", Team("A"), Team("B")))
    card = queue.current()
    display = {}
    m._skip_failed(st, display, queue, ("game:1", "game", None), card)
    check("contain/a failing alert is dropped, the rotation left alone",
          queue.current() is None and "advance" not in display, display)

    # The renderers themselves, fed what a feed can actually send: nulls,
    # numbers where text goes, a colour out of range, a year-1 date.
    if EMULATE:
        from app.render import cfb_bug, final_bug, mlb_bug, nba_bug, nfl_bug, schedule_bug
        bugs = {"mlb": mlb_bug, "nfl": nfl_bug, "cfb": cfb_bug, "nba": nba_bug}
        raised = []
        for sport, state_ in itertools.product(bugs, ("pre", "live", FINAL)):
            g = Game("g", sport, Team(None, None, None, "", None),
                     Team("PIT", 10**12, (300, -1, 2)), state=state_, period=None,
                     status_detail=None, start_utc="0001-01-01T00:00:00Z",
                     detail={"clock": None, "yardline": 35, "down_distance": None,
                             "bases": None, "balls": None, "timeouts_away": "2"})
            fns = [bugs[sport].draw, final_bug.draw] + [
                lambda c, g, k=k: schedule_bug.draw(c, g, k) for k in schedule_bug.LOOKS]
            for fn in fns:
                try:
                    fn(StrictCanvas(), g)
                except Exception as e:  # noqa: BLE001 -- reported as a failure
                    raised.append(f"{sport}/{state_}: {type(e).__name__}: {e}")
        check("contain/odd feed data draws", not raised, raised[:3])

    # Alerts time themselves on the monotonic clock: NTP stepping the wall
    # clock back an hour at boot must not hold a card on screen for an hour.
    a = Alert("x", 8.0)
    a.start()
    a.started -= 9.0
    with mock.patch("time.time", return_value=0.0):
        check("contain/a clock jump doesn't hold an alert", a.expired, a.elapsed)

    # Pushes from the poller and the web server against pops from the render
    # loop: iterating the queue while another thread grows it used to raise.
    q, errors, done = AlertQueue(duration=0.0), [], threading.Event()

    def pusher():
        try:
            while not done.is_set():
                q.push("card")
        except Exception as e:  # noqa: BLE001 -- reported as a failure
            errors.append(e)

    t = threading.Thread(target=pusher, daemon=True)
    t.start()
    try:
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            q.current()
            q.pending_count  # noqa: B018 -- the read is the test
    except Exception as e:  # noqa: BLE001 -- reported as a failure
        errors.append(e)
    finally:
        done.set()
        t.join(1)
    check("contain/alert queue is thread safe", not errors, errors[:1])
    print("  threads restart, errors throttled, failed screens skipped, odd data drawn")


# -- render -----------------------------------------------------------------

class StrictCanvas:
    """A canvas held to what the REAL bindings accept.

    Two things it is stricter about than the emulator, both of which are
    invisible on a laptop and broken on hardware:

      * anything drawn outside the panel;
      * float coordinates or colours. RGBMatrixEmulator quietly accepts a
        numpy-ish float, hzeller's C binding raises TypeError -- so an
        un-rounded bit of trigonometry runs fine for months in testing and
        then takes the display down the first time it runs on the Pi.
    """

    def __init__(self):
        self.width, self.height = WIDTH, HEIGHT
        self.escaped: list = []
        self.floats: list = []
        self.lit = 0

    def Clear(self):
        self.escaped, self.floats, self.lit = [], [], 0

    def SetPixel(self, x, y, r, g, b):
        for value in (x, y, r, g, b):
            if isinstance(value, float) or not isinstance(value, int):
                self.floats.append((x, y, r, g, b))
                break
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            self.escaped.append((int(x), int(y)))
        elif r or g or b:
            self.lit += 1


WEATHER_SAMPLES = [
    {"temp": t, "is_day": d, "condition": c, "icon": i, "high": hi, "low": lo,
     "sunrise": "2026-09-02T06:42", "sunset": "2026-09-02T19:38"}
    for t, hi, lo in ((72, 81, 64), (-14, 3, -22), (104, 108, 88), (0, 5, -3))
    for c, i in (("CLEAR", "clear"), ("PARTLY CLOUDY", "cloud"),
                 ("FREEZING DRIZZLE", "rain"), ("SNOW SHOWERS", "snow"))
    for d in (True, False)
]

MESSAGES = ["", "GO", "GO BUCKEYES",
            "Happy birthday to the best sister in the whole entire world",
            "SUPERCALIFRAGILISTICEXPIALIDOCIOUSANTIDISESTABLISHMENTARIANISM",
            "a b c d e f g h i j k l m n o p q r s t u v w x y z 1 2 3"]

THEMES = [Theme(), Theme(scale=MIN_SCALE), Theme(scale=70),
          Theme(main=to_rgb("#FF3232"), accent=to_rgb("#4090FF")),
          Theme(main=to_rgb("#00DC3C"), accent=to_rgb("#FFC400"), scale=55)]


def _countdowns():
    now = datetime.datetime.now()
    return [{"id": f"c{i}", "label": label,
             "target_iso": (now + datetime.timedelta(seconds=off)).isoformat()}
            for i, (label, off) in enumerate([
                ("NFL KICKOFF", 86400 * 23), ("TOMORROW", 86400), ("SOON", 3600),
                ("SECONDS", 30), ("NOW", 0), ("JUST PASSED", -60),
                ("YESTERDAY", -86400 * 2), ("", 86400 * 400),
                ("A VERY LONG COUNTDOWN LABEL INDEED", 86400 * 3)])]


class FakeState:
    """Just enough of AppState for the face renderer."""

    def __init__(self, weather, seconds=False):
        self.clock_seconds = seconds
        self.weather = weather
        self.weather_units = "f"
        self.message_text = "HAPPY BIRTHDAY MOM"
        self.countdowns = _countdowns()
        self.lifestyle_colors = {s: {"main": "#FFFFFF", "accent": "#808080"} for s in SCREENS}
        self.lifestyle_scale = {s: 100 for s in SCREENS}


def _bet_fixtures():
    """A six-leg parlay with long names, an under, and progress for all of it."""
    from app.bets import Bet, BetBook, evaluate, OVER, UNDER
    book = BetBook()
    specs = [("CHRISTIAN MCCAFFREY", "rush_rec_yds", "Rush + Rec Yards", 100),
             ("BROCK PURDY", "pass_yds", "Passing Yards", 250),
             ("GEORGE KITTLE", "rec", "Receptions", 5),
             ("DEEBO SAMUEL", "anytime_td", "Anytime TD", 1),
             ("JAKE MOODY", "fg_made", "Field Goals Made", 2),
             ("BRANDON AIYUK", "rec_yds", "Receiving Yards", 60)]
    legs = [book.add(Bet("nfl", "g", str(i), n, "SF", s, lab, OVER, float(g)))
            for i, (n, s, lab, g) in enumerate(specs)]
    parlay = book.add_parlay("A PARLAY NAME FAR TOO LONG TO FIT", [b.id for b in legs])
    under = book.add(Bet("nfl", "g", "9", "BROCK PURDY", "SF", "pass_int",
                         "Interceptions Thrown", UNDER, 1.0))
    by = {b.id: evaluate(b, v, False) for b, v in zip(legs, (57, 180, 5, 0, 1, 12))}
    by[under.id] = evaluate(under, 2, False)
    return book, legs, parlay, under, by


def _at(event, elapsed):
    """An alert `elapsed` seconds into its animation."""
    from app.alerts import Alert
    a = Alert(event, event.duration)
    a.start()
    a.started -= elapsed
    return a


def check_render(quick=False):
    section("RENDER")
    if not EMULATE:
        # The sweep draws into a stand-in canvas to inspect every pixel.
        # hzeller's DrawText is C and takes a real Canvas, so it can't be
        # pointed at one -- this sweep belongs on the laptop, where the whole
        # graphics layer is Python. Everything else here runs fine on the Pi.
        print("  skipped: needs the emulator (real DrawText won't take a "
              "stand-in canvas).\n  Run it on the laptop, or with MATRIX_EMULATE=1.")
        return
    drawn = [0]
    blank: list = []

    def draw(name, fn):
        canvas = StrictCanvas()
        try:
            fn(canvas)
        except Exception as e:
            FAILURES.append(f"render/{name}: {type(e).__name__}: {e}\n"
                            f"    {traceback.format_exc().strip().splitlines()[-1]}")
            return
        drawn[0] += 1
        if canvas.escaped:
            FAILURES.append(f"render/{name}: {len(canvas.escaped)} pixels drawn off-panel, "
                            f"e.g. {canvas.escaped[:4]}")
        if canvas.floats:
            FAILURES.append(f"render/{name}: non-int arguments to SetPixel, which the real "
                            f"bindings reject: e.g. {canvas.floats[0]}")
        if canvas.lit == 0:
            blank.append(name)

    times = [(h, m) for h, m in ((0, 0), (1, 11), (9, 59), (12, 0), (23, 59))]
    if quick:
        times = times[:1]

    import unittest.mock as mock
    for style, secs, date, dial, theme in itertools.product(
            clock.STYLES, (False, True), (False, True), (False, True), THEMES):
        draw(f"clock/{style} sec={secs} date={date} dial={dial} scale={theme.scale}",
             lambda c, s=style, x=secs, d=date, g=dial, t=theme:
                 clock.draw(c, s, x, t, show_date=d, analog_digital=g))
    for (hh, mm), style in itertools.product(times, clock.STYLES):
        stamp = datetime.datetime(2026, 9, 2, hh, mm, 37).astimezone()
        with mock.patch.object(clock, "_now", return_value=stamp):
            draw(f"clock/{style} at {hh:02d}:{mm:02d}",
                 lambda c, s=style: clock.draw(c, s, True, Theme(), show_date=True))

    for sample in WEATHER_SAMPLES:
        draw(f"weather/{sample['icon']} {sample['temp']}",
             lambda c, w=sample: wx.draw(c, w, "f"))
    for t_, cond, hilo, sun, theme in itertools.product(
            (False, True), (False, True), (False, True), (False, True), THEMES):
        draw(f"weather/rows t={t_} c={cond} h={hilo} s={sun} scale={theme.scale}",
             lambda c, a=t_, b=cond, d=hilo, e=sun, th=theme:
                 wx.draw(c, WEATHER_SAMPLES[0], "f", th, show_time=a, show_conditions=b,
                         show_hilo=d, show_sun=e))
    draw("weather/no reading", lambda c: wx.draw(c, None, "f"))
    draw("weather/bad sun times",
         lambda c: wx.draw(c, dict(WEATHER_SAMPLES[0], sunrise="x", sunset="y"), "f"))

    for text, theme in itertools.product(MESSAGES, THEMES):
        draw(f"message/{text[:16]!r} scale={theme.scale}",
             lambda c, m=text, t=theme: msg.draw(c, m, t))
    draw("message/None", lambda c: msg.draw(c, None))

    for entry, theme in itertools.product(_countdowns(), THEMES):
        draw(f"countdown/{entry['label'][:16]!r} scale={theme.scale}",
             lambda c, e=entry, t=theme: cd.draw(c, e, t))
    draw("countdown/bad date", lambda c: cd.draw(c, {"label": "X", "target_iso": "nope"}))
    draw("countdown/no target", lambda c: cd.draw(c, {"label": "X"}))

    for layout, comp, weather, secs in itertools.product(
            faces.LAYOUTS, faces.COMPLICATIONS, (WEATHER_SAMPLES[0], None), (False, True)):
        slots = [{"kind": comp, "countdown_id": "c0"}
                 for _ in range(faces.slot_count(layout))]
        draw(f"face/{layout} {comp} wx={weather is not None} sec={secs}",
             lambda c, f={"layout": layout, "slots": slots}, s=FakeState(weather, secs):
                 faces.draw(c, f, s))
    draw("face/dangling countdown",
         lambda c: faces.draw(c, {"layout": "quad", "slots": [
             {"kind": "time"}, {"kind": "temp"},
             {"kind": "countdown", "countdown_id": "gone"}, {}]},
             FakeState(WEATHER_SAMPLES[0])))
    draw("face/unknown layout",
         lambda c: faces.draw(c, {"layout": "nope", "slots": [{"kind": "time"}]},
                              FakeState(None)))
    draw("face/unknown complication",
         lambda c: faces.draw(c, {"layout": "solo", "slots": [{"kind": "zzz"}]},
                              FakeState(None)))

    # The sports screens too -- they're the older code and get the same
    # off-panel and int-argument treatment. Fixtures come from tools/preview.py
    # rather than a second set written here.
    from tools.preview import demo_games
    from app.render import mlb_bug, nfl_bug, cfb_bug, schedule_bug
    from app.sources.base import PRE
    bugs = {"mlb": mlb_bug, "nfl": nfl_bug, "cfb": cfb_bug}
    for game in demo_games():
        if game.state == PRE:
            for look in schedule_bug.LOOKS:
                draw(f"schedule/{look} {game.id}",
                     lambda c, g=game, k=look: schedule_bug.draw(c, g, k))
        else:
            draw(f"bug/{game.sport} {game.id}",
                 lambda c, g=game: bugs[g.sport].draw(c, g))
    # College carries ranks the other two don't, and they shift the layout.
    ranked = demo_games()[4]
    ranked.sport = "cfb"
    ranked.detail = dict(ranked.detail, rank_away=1, rank_home=25)
    draw("bug/cfb ranked", lambda c: cfb_bug.draw(c, ranked))
    for look in schedule_bug.LOOKS:
        draw(f"schedule/{look} ranked",
             lambda c, k=look: schedule_bug.draw(c, ranked, k))

    # The setup screens -- the ones a person sees when something is wrong, so
    # the ones that most need to be legible and in-bounds.
    from app.render import setup_screen
    for net, label in ((({"supported": True, "hotspot": True, "online": False}), "hotspot"),
                       (({"supported": True, "hotspot": False, "online": False}), "connecting")):
        for phase in (0, 5):
            draw(f"setup/{label} phase={phase}",
                 lambda c, n=net, p=phase: setup_screen.draw(c, n, p, "sportsbug.local"))
    # A failed join: the reason rotates in ahead of the instructions, and has
    # to fit whatever SSID and reason it's given.
    for ssid, detail in (("Friend WiFi", "The password for Friend WiFi was rejected."),
                         ("A Friend's Very Long Network Name", "Couldn't see it — in range?"),
                         ("X", "Joined X but it never gave the panel an address.")):
        failed = {"supported": True, "hotspot": True, "online": False,
                  "last_join": {"ssid": ssid, "ok": False, "detail": detail, "at": 0}}
        for phase in (0, 4, 8):
            draw(f"setup/join failed {ssid[:12]!r} phase={phase}",
                 lambda c, n=failed, p=phase: setup_screen.draw(c, n, p, "sportsbug.local"))
    check("setup/online shows nothing",
          setup_screen.draw(StrictCanvas(), {"supported": True, "online": True,
                                             "hotspot": False}, 0, "x") is False,
          "an online panel should fall through to the rotation")

    # Every font must render W and M with a visible vertex, or NO WIFI reads
    # as NO HIFI -- see bigtext.VERTEX_BLIND.
    for name in bigtext.SAFE_LADDER:
        for ch in "WM":
            px = set(bigtext._pixels(name, ch))
            xs = [p[0] for p in px]
            ys = [p[1] for p in px]
            solid = sum(1 for y in range(min(ys), max(ys) + 1)
                        if all((x, y) in px for x in range(min(xs), max(xs) + 1)))
            check(f"font/{name} {ch} vertex", solid <= 1,
                  f"{solid} fully-solid rows -- reads as {'H' if ch == 'W' else 'N'}")

    # Bet and fantasy cards. One card per leg puts far more of these on the
    # panel than the old merged alerts did, so every kind gets the in-bounds
    # treatment -- in both styles, parlay leg and straight bet, and at several
    # points through its animation, since the bar and the band both move.
    from app.bet_events import (PROGRESS, LEG_HIT, BET_HIT, PARLAY_HIT, PARLAY_TICKET,
                                bet_card, add_tickets)
    from app.fantasy_events import FantasyEvent
    from app.render import bet_alert, fantasy_alert
    book, legs, parlay, under, by = _bet_fixtures()
    for kind, style, bet, t in itertools.product(
            (PROGRESS, LEG_HIT, BET_HIT), ("full", "banner"), (legs[0], legs[3], under),
            (0.2, 0.6, 3.0)):
        ev = bet_card(kind, bet, by[bet.id], "k", book, by, styles={kind: style},
                      before=0.4 * bet.goal, delta=0.3 * bet.goal)
        draw(f"bet/{kind} {style} {bet.stat} t={t}",
             lambda c, e=ev, tt=t: bet_alert.draw(c, _at(e, tt)))
    hit = bet_card(PARLAY_HIT, legs[0], by[legs[0].id], "p", book, by)
    hit.legs_hit = hit.legs_total = len(legs)
    for t in (0.3, 1.0, 2.5):
        draw(f"bet/parlay hit t={t}", lambda c, tt=t: bet_alert.draw(c, _at(hit, tt)))
    lead = bet_card(PROGRESS, legs[0], by[legs[0].id], "k", book, by)
    ticket = [e for e in add_tickets([lead], book, by, 4.0, "t") if e.kind == PARLAY_TICKET]
    check("render/a parlay run closes with its ticket", len(ticket) == 1,
          "no ticket card after a full-screen leg card")
    for t in (0.1, 4.5):
        draw(f"bet/ticket t={t}", lambda c, tt=t: bet_alert.draw(c, _at(ticket[0], tt)))

    # Legs per parlay screen: both layouts on every page, the ticket card
    # following the setting, and a whole leg drawn in ONE color -- before the
    # game that's white, not the grey numbers beside white names it used to be.
    from app.bets import LEGS_PER_PAGE_CHOICES, LIVE, PENDING, evaluate
    from app.render.widgets import WHITE as _WHITE
    from app.render import bets_page
    progs = [by[b.id] for b in legs] + [by[under.id]]
    for per in LEGS_PER_PAGE_CHOICES:
        for pg in range(bets_page.page_count(progs, per)):
            draw(f"bet/parlay {per} a screen, page {pg}",
                 lambda c, n=per, q=pg: bets_page.draw_parlay(c, parlay, progs, page=q,
                                                              per_page=n))
    check("render/3 legs a screen: 7 legs take 3 screens",
          bets_page.page_count(progs, 3) == 3 and bets_page.page_count(progs, 4) == 2,
          (bets_page.page_count(progs, 3), bets_page.page_count(progs, 4)))
    t3 = [e for e in add_tickets([lead], book, by, 4.0, "t", 3) if e.kind == PARLAY_TICKET]
    check("render/the ticket card follows legs per screen",
          t3 and t3[0].legs_per_page == 3 and t3[0].context_pages == 2
          and t3[0].duration == 8.0, t3 and (t3[0].legs_per_page, t3[0].context_pages))
    for t in (0.1, 4.5):
        draw(f"bet/ticket 3 a screen t={t}", lambda c, tt=t: bet_alert.draw(c, _at(t3[0], tt)))

    class _Colors:
        width, height = WIDTH, HEIGHT

        def __init__(self):
            self.px = {}

        def SetPixel(self, x, y, r, g, b):
            self.px[(x, y)] = (r, g, b)

        def Clear(self):
            self.px.clear()
    pre = [evaluate(p.bet, None, False) for p in progs]
    for per in LEGS_PER_PAGE_CHOICES:
        c = _Colors()
        bets_page.draw_parlay(c, parlay, pre, page=0, per_page=per)
        rows = {rgb for (x, y), rgb in c.px.items() if 14 <= y <= 57 and any(rgb)}
        check(f"render/{per}-leg parlay before kickoff is all white",
              rows <= {bets_page.STATUS_COLOR[PENDING], _WHITE}
              and min(min(c) for c in rows) >= 200, rows)
        # Live: names stay white, only the numbers (and marks) turn yellow.
        live = [evaluate(p.bet, 1, False) for p in progs]
        c = _Colors()
        bets_page.draw_parlay(c, parlay, live, page=0, per_page=per)
        rows = {rgb for (x, y), rgb in c.px.items() if 14 <= y <= 57 and any(rgb)}
        lit = {rgb for (x, y), rgb in c.px.items() if 14 <= y <= 57 and x < 40 and x > 10}
        check(f"render/{per}-leg parlay live: white names, yellow numbers",
              _WHITE in rows and bets_page.STATUS_COLOR[LIVE] in rows
              and lit == {_WHITE}, (rows, lit))
    for style, teams in itertools.product(("full", "banner"),
                                          (["Yung Gunz"], ["Yung Gunz", "The Other League"])):
        fe = FantasyEvent(kind="touch", athlete_id="1", player_name="Christian McCaffrey",
                          position="RB", teams=teams, description="12-yard reception",
                          play_id="p", key="f", style=style, overlay=style == "banner")
        draw(f"fantasy/{style} teams={len(teams)}",
             lambda c, e=fe: fantasy_alert.draw(c, _at(e, 1.0)))

    # Blank is correct for "nothing configured" screens; anything else is a bug.
    expected_blank = ("message/''", "message/None", "countdown/bad date",
                      "countdown/no target", "face/no-slots", "face/unknown complication")
    odd = [b for b in blank
           if not b.startswith(expected_blank) and "wx=False" not in b]
    check("render/nothing blank unexpectedly", not odd, f"{odd[:6]}")
    print(f"  {drawn[0]} screens drawn, none outside {WIDTH}x{HEIGHT}, "
          f"{len(blank)} intentionally blank")


# -- alerts -----------------------------------------------------------------

def _check_alert_regressions(gid, plays):
    """Pipeline bugs found by an end-to-end pass over the recorded game."""
    import types
    from app import main as app_main
    from app.bets import Bet, BetBook, OVER, UNDER
    from app.bet_events import BetEventDetector, LEG_HIT, PROGRESS
    from app.fantasy import FantasyBook, FantasyPlayer
    from app.fantasy_events import FantasyEventDetector, match_defense, DEFENSE
    from app.moments import MomentAssembler, PlayEngine
    from app.sources.base import Game, Team, PRE, LIVE
    from app.sources import mlb_stats

    # The core feed's `team` is who has the ball AFTER the play: on both BUF
    # interceptions here it's BUF. DST alerts keyed off it never fired.
    abbrev = {"2": "BUF", "5": "CLE"}
    picks = [dict(p, team=abbrev.get(p.get("team_id"), "")) for p in plays
             if "interception" in (p.get("type") or "").lower()]
    fb = FantasyBook()
    team = fb.add_team("T")
    fb.toggle_starting(fb.add_player(team.id, FantasyPlayer("DEF:BUF", "BUF D/ST", "DEF",
                                                            "BUF")).id)
    det = FantasyEventDetector()
    got = [e for p in picks for e in det.detect_play(p, fb) if e.kind == DEFENSE]
    check("fantasy/a DST alerts on its interceptions (recorded feed)",
          len(picks) == 2 and len(got) == 2, f"{len(got)} of {len(picks)}")
    live = {"type": "Pass Interception Return", "turnover": True, "team": "BUF",
            "offense": "CLE"}
    check("fantasy/a DST alerts on its interceptions (live feed)",
          match_defense(live, "BUF") and not match_defense(live, "CLE"), "")

    # A parlay already lost goes quiet: Sanders' INT busts the under on play
    # 55, and Sherfield's fourth catch three plays later is no LEG HIT.
    book = BetBook()
    dead = book.add(Bet("nfl", gid, "4432762", "S", "CLE", "pass_int", "INT", UNDER, 0.0))
    leg = book.add(Bet("nfl", gid, "3122168", "T", "BUF", "rec", "Receptions", OVER, 4.0))
    book.add_parlay("LOST", [dead.id, leg.id])
    engine, game, cards = PlayEngine(), types.SimpleNamespace(id=gid), []
    engine.step(game, plays[:1], book, now=0.0)
    for i in range(2, len(plays) + 1):
        cards += [c for m in engine.step(game, plays[:i], book, now=float(i))[1]
                  for c in m.cards]
    after = cards[next((i for i, c in enumerate(cards) if c.bet.id == dead.id), 0):]
    check("moments/a lost parlay stops celebrating its other legs",
          [c.bet.id for c in after] == [dead.id] and after[0].progress.status == "busted",
          f"{[(c.kind, c.bet.stat) for c in after]}")

    # Box-score bets (baseball): an under passing its goal gets its red card
    # too, not silence -- and the stats it's tracked on are actually requested.
    bb = BetBook()
    u = bb.add(Bet("mlb", "1", "9", "B", "CLE", "so", "Strikeouts", UNDER, 1.0))
    from app.bets import evaluate
    bdet = BetEventDetector()
    bdet.detect([evaluate(u, 1, False)], bb)
    busts = bdet.detect([evaluate(u, 2, False)], bb)
    check("bets/a box-score under busting gets its card",
          [(e.kind, e.progress.status) for e in busts] == [(PROGRESS, "busted")], f"{busts}")
    import inspect
    src = inspect.getsource(mlb_stats._batting_stats) + inspect.getsource(mlb_stats._pitching_stats)
    read = set(re.findall(r'put\("\w+", "(\w+)"\)', src)) | {"outs", "inningsPitched"}
    missing = read - set(mlb_stats.BOX_FIELDS.split(","))
    check("bets/every MLB stat read is requested", not missing, f"not in BOX_FIELDS: {missing}")

    # A game that goes live between scoreboard polls: its opening plays must
    # be new, not swallowed as the silent "joined mid-game" seed.
    state = AppState()
    td = next(i for i, p in enumerate(plays) if "touchdown" in (p.get("type") or "").lower())
    scorer = next(a["athlete_id"] for a in plays[td]["participants"] if a["role"] == "scorer")
    state.bets.add(Bet("nfl", gid, scorer, "X", "BUF", "anytime_td", "Anytime TD", OVER, 1.0))
    g = Game(gid, "nfl", Team("BUF"), Team("CLE"), state=PRE)
    feed = types.SimpleNamespace(all_plays=lambda _gid: [dict(p) for p in plays[:td + 1]])
    tracker = types.SimpleNamespace(box_value=lambda *a: None)
    engine, asm, nxt = PlayEngine(), MomentAssembler(), {}
    state.persist = lambda: None
    real_abbrev = app_main.with_team_abbrev
    app_main.with_team_abbrev = dict      # offline: no team-list fetch
    try:
        for now, st in ((0.0, PRE), (100.0, LIVE)):
            g.state = st
            app_main._follow_plays(state, object(), [g], engine, asm, tracker, feed, nxt,
                                   set(), {}, now)
    finally:
        app_main.with_team_abbrev = real_abbrev
    hits = [c for m in asm.release(0.0, now=1000.0) for c in m.cards
            if getattr(c, "kind", "") in (LEG_HIT, "bet_hit")]
    check("moments/a game met before kickoff announces its opening TD", len(hits) == 1,
          f"{len(hits)} hit cards")

    # Cards waiting out the broadcast delay for a bet deleted meanwhile.
    state.bets.clear()
    check("alerts/a deleted bet's delayed card is dropped",
          app_main._still_wanted(state, [hits[0]] if hits else []) == [], "")

def check_alerts():
    """The bet/fantasy alert pipeline, end to end, against a recorded game."""
    section("ALERTS")
    import json
    import math
    import types
    from app.alerts import AlertQueue, MAX_MOMENTS
    from app.bets import (Bet, BetBook, evaluate, normalize_goal, legacy_goal,
                          OVER, UNDER, HIT, LIVE, BUSTED)
    from app.bet_events import LEG_HIT, BET_HIT
    from app.events import Event
    from app.moments import ASSEMBLY_WINDOW, Moment, MomentAssembler, PlayEngine
    from app.sources.base import Team

    # Goals are inclusive, and old saved bets must settle exactly as before.
    over = Bet("nfl", "g", "p", "X", "T", "rec", "Receptions", OVER, 4.0)
    check("goal/over hits ON reaching it",
          evaluate(over, 3, False).status == LIVE and evaluate(over, 4, False).status == HIT,
          "OVER 4 must hit on the fourth, not the fifth")
    under = Bet("nfl", "g", "p", "X", "T", "pass_int", "INT", UNDER, 1.0)
    check("goal/under survives on it, busts past it",
          evaluate(under, 1, False).status == LIVE and evaluate(under, 2, False).status == BUSTED,
          "UNDER 1 means one or fewer")
    check("goal/typed book lines round to the goal",
          normalize_goal(OVER, 79.5) == 80 and normalize_goal(UNDER, 1.5) == 1, "")
    check("goal/old saved bets settle the same",
          legacy_goal(OVER, 79.5) == 80 and legacy_goal(OVER, 4) == 5
          and legacy_goal(UNDER, 1.5) == 1, "a config from before goals would change outcome")

    # Play-derived stats against the official line. An OVERcount is the one
    # failure this can't have: it could fire a false LEG HIT.
    from app.sources.nfl_plays import load_recorded
    from app.sources.nfl_playstats import accumulate
    from app.sources.nfl_stats import player_stats, game_players
    gid = "401873294"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    site_path = os.path.join(root, "data", "nfl", f"{gid}.json")
    plays = load_recorded(gid)
    if not plays or not os.path.exists(site_path):
        print("  play-stat checks skipped: recording not present")
    else:
        site = json.load(open(site_path))
        derived = accumulate(plays)
        keys = ["pass_yds", "pass_td", "pass_cmp", "pass_att", "pass_int", "rush_yds",
                "rush_att", "rush_td", "rec", "rec_yds", "rec_td", "rush_rec_yds",
                "anytime_td", "fg_made", "xp_made", "kick_pts"]
        cells = exact = 0
        overcounts = []
        for pl in game_players(site):
            official, mine = player_stats(site, pl["id"]), derived.get(pl["id"], {})
            for k in keys:
                o, m = official.get(k), mine.get(k)
                if o is None and not m:
                    continue
                cells += 1
                if abs((o or 0) - (m or 0)) < 1e-6:
                    exact += 1
                elif (m or 0) > (o or 0):
                    overcounts.append(f"{pl['name']} {k} {m:g}>{o or 0:g}")
        check("plays/never overcount", not overcounts, f"{overcounts[:4]}")
        check("plays/match the official line", exact == cells, f"{exact}/{cells} exact")
        print(f"  play-derived stats: {exact}/{cells} cells exact against the box score")

        # One player in two parlays: a card for EACH, first ticket first.
        top = max(derived.items(), key=lambda kv: kv[1].get("rush_rec_yds", 0))[0]
        total = derived[top]["rush_rec_yds"]
        book = BetBook()
        a = book.add(Bet("nfl", gid, top, "X", "T", "rush_rec_yds", "Rush + Rec Yards",
                         OVER, float(math.ceil(total * .5))))
        b = book.add(Bet("nfl", gid, top, "X", "T", "rush_rec_yds", "Rush + Rec Yards",
                         OVER, float(math.ceil(total) + 15)))
        book.add_parlay("FIRST", [a.id])
        book.add_parlay("SECOND", [b.id])
        engine, game, moments = PlayEngine(), types.SimpleNamespace(id=gid), []
        for i in range(1, len(plays) + 1):
            moments += engine.step(game, plays[:i], book, now=float(i))[1]
        names = [[c.parlay.name for c in m.cards if getattr(c, "parlay", None)]
                 for m in moments]
        both = [n for n in names if "FIRST" in n and "SECOND" in n]
        check("moments/one player in two parlays gets a card in EACH", bool(both),
              "the second ticket never got its own card")
        check("moments/each moment runs one ticket before the next",
              all(n.index("FIRST") < n.index("SECOND") for n in both), f"{both[:2]}")
        hits = [c for m in moments for c in m.cards if getattr(c, "kind", "") in (LEG_HIT, BET_HIT)]
        check("moments/a hit fires once, on the play that crosses the goal",
              len(hits) == 1 and (hits[0].before or 0) < hits[0].bet.goal <= hits[0].progress.value,
              f"{len(hits)} hit cards")
        check("moments/joining mid-game is silent",
              PlayEngine().step(game, plays[:90], book, now=1.0)[1] == [],
              "a restart mid-game replayed the first half")
        _check_alert_regressions(gid, plays)

    # A touchdown's score card leads its own play, the PAT isn't a second
    # alert, a score with no play still goes out, and the delay applies once.
    def score(points, away, home, key):
        return Event(kind="score", game_id="G", sport="nfl", team=Team("SF", home),
                     opponent=Team("LAR", away), points=points, label="TOUCHDOWN",
                     away=Team("LAR", away), home=Team("SF", home), period="2ND", key=key)
    asm = MomentAssembler()
    asm.add_moment(Moment(game_id="G", key="play:1", cards=["bet card"], detected_at=100.0,
                          scoring=True, away_score=0, home_score=7, expect_score=True))
    check("assembly/a scoring play waits for its score", asm.release(0.0, now=101.0) == [], "")
    asm.add_score(score(6, 0, 6, "td"), now=102.0)
    out = asm.release(0.0, now=102.5)
    check("assembly/the score card leads its play's cards",
          len(out) == 1 and isinstance(out[0].cards[0], Event) and out[0].cards[1] == "bet card",
          f"{out and out[0].cards}")
    asm.add_score(score(1, 0, 7, "pat"), now=104.0)
    check("assembly/the PAT after a shown touchdown is absorbed",
          asm.release(0.0, now=130.0) == [], "the extra point fired as a second alert")
    lone = MomentAssembler()
    lone.add_score(score(3, 3, 0, "fg"), now=0.0)
    check("assembly/an unpaired score still goes out",
          len(lone.release(0.0, now=ASSEMBLY_WINDOW + 0.1)) == 1, "")
    once = MomentAssembler()
    once.add_moment(Moment(game_id="G", key="x", cards=["c"], detected_at=0.0))
    check("assembly/broadcast delay applies exactly once",
          once.release(10.0, now=9.9) == [] and len(once.release(10.0, now=10.0)) == 1, "")

    # The queue never splits a moment, and sheds routine progress first.
    class Card:
        def __init__(self, name, kind="bet_progress"):
            self.name, self.kind, self.duration = name, kind, 1.0
    q = AlertQueue(duration=1.0)
    q.push_moment(Moment(game_id="A", key="a", cards=[Card("a1"), Card("a2")], detected_at=0))
    q.push_moment(Moment(game_id="B", key="b", cards=[Card("b1")], detected_at=1))
    shown = []
    for _ in range(3):
        alert = q.current()
        shown.append(alert.event.name)
        alert.started -= 10
    check("queue/a moment plays through before the next", shown == ["a1", "a2", "b1"], f"{shown}")
    q = AlertQueue(duration=1.0)
    q.push_moment(Moment(game_id="A", key="hit", cards=[Card("hit", LEG_HIT)], detected_at=0))
    for i in range(MAX_MOMENTS + 3):
        q.push_moment(Moment(game_id="A", key=f"p{i}", cards=[Card(f"p{i}")], detected_at=i + 1))
    check("queue/backed up, a leg landing survives and progress goes",
          q.current().event.name == "hit", "")


# -- frame budget -----------------------------------------------------------

class _BoundsCanvas:
    """Records any pixel drawn off the 128 x 64 panel."""
    width, height = WIDTH, HEIGHT

    def __init__(self):
        self.outside = []

    def SetPixel(self, x, y, r, g, b):
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            self.outside.append((x, y))

    def Clear(self):
        pass


class NullCanvas:
    width, height = WIDTH, HEIGHT

    def SetPixel(self, x, y, r, g, b):
        pass

    def Clear(self):
        pass


def check_budget():
    section("FRAME BUDGET")
    if not EMULATE:
        # Same reason as RENDER: the real DrawText only takes a real canvas.
        # This is a laptop-side estimate anyway -- see pi_factor below.
        print("  skipped: needs the emulator. Run it on the laptop.")
        return
    canvas, theme = NullCanvas(), Theme()
    weather = WEATHER_SAMPLES[0]
    entry = _countdowns()[0]
    cases = [
        ("clock segment", lambda: clock.draw(canvas, "segment", True, theme, show_date=True)),
        ("clock digital", lambda: clock.draw(canvas, "digital", True, theme, show_date=True)),
        ("clock analog", lambda: clock.draw(canvas, "analog", True, theme, analog_digital=True)),
        ("weather", lambda: wx.draw(canvas, weather, "f", theme, show_hilo=True)),
        ("countdown", lambda: cd.draw(canvas, entry, theme)),
        ("message", lambda: msg.draw(canvas, "Happy birthday to the best sister", theme)),
    ]
    from app.bet_events import PROGRESS, bet_card
    from app.render import bet_alert
    book, legs, _parlay, _under, by = _bet_fixtures()
    card = bet_card(PROGRESS, legs[0], by[legs[0].id], "b", book, by, before=45, delta=12)
    cases.append(("bet card", lambda: bet_alert.draw(canvas, _at(card, 0.5))))
    # A Pi Zero 2 is roughly this much slower than a development laptop at
    # pure Python; the budget is judged against the scaled figure, not the
    # local one, because the local one always looks fine.
    pi_factor = 15
    budget_ms = 1000 / 30
    worst = 0.0
    for name, fn in cases:
        fn()
        start = time.perf_counter()
        for _ in range(200):
            fn()
        ms = (time.perf_counter() - start) / 200 * 1000
        worst = max(worst, ms * pi_factor)
        print(f"  {name:16} {ms:6.3f} ms   ~{ms * pi_factor:5.1f} ms on a Pi")
    check("budget/fits 30fps", worst < budget_ms * 0.6,
          f"worst case ~{worst:.1f} ms of a {budget_ms:.1f} ms frame")


# -- wall (v2) ----------------------------------------------------------------

def check_wall(quick=False):
    """Every widget at every size it can be placed at, every template, the
    v1 migration, and what a face costs a Pi Zero per frame."""
    section("WALL")
    import datetime
    from app.wall import faces as fc, render as wr, widgets as wd
    from app.sources.base import Game, Team

    class WallState:
        weather = dict(WEATHER_SAMPLES[0], kind="partly", days=[
            {"date": "2026-11-0%d" % d, "high": 70, "low": 50, "kind": k, "condition": "X"}
            for d, k in zip(range(3, 8), ("clear", "rain", "snow", "storm", "fog"))])
        weather_fetched_at = 1.0
        weather_lat = 41.0
        countdowns = _countdowns()
        active_sports = ["nfl"]

        def games_for_sport(self, sport):
            return [Game("g", sport, Team("PIT", 17), Team("CLE", 24), state="live",
                         period="3RD", detail={"clock": "7:41"})]

    st = WallState()
    cd_id = st.countdowns[0]["id"]
    drawn = errors = outside = 0
    now = datetime.datetime(2026, 11, 3, 22, 8, 37).astimezone()
    variants = {
        "clock": [{"style": s, "seconds": True, "date": True, "dial_time": True}
                  for s in ("digital", "analog", "segment")],
        "weather": [{"view": v, "conditions": True, "sun": True}
                    for v in ("now", "today", "forecast", "sun")] + ["no-data"],
        "countdown": [{"countdown_id": cd_id}, {}],
        "team": [{"team": "nfl:CLE"}, {"team": "nfl:XXX"}, {}],
        "message": [{"text": "A long message that has to wrap over several lines"}, {}],
    }
    sizes = [(w, h) for w in range(1, fc.COLS + 1) for h in range(1, fc.ROWS + 1)]
    if quick:
        sizes = [(2, 1), (4, 2), (8, 4), (3, 2), (5, 4)]
    for kind, spec in wd.WIDGETS.items():
        for opts in variants.get(kind, [{}]):
            for w, h in sizes:
                if w < spec["min"][0] or h < spec["min"][1]:
                    continue
                saved = st.weather
                if opts == "no-data":
                    st.weather, opts_ = None, {}
                else:
                    opts_ = opts
                face = fc.clean_face({"widgets": [{"kind": kind, "x": 0, "y": 0, "w": w, "h": h,
                                                   "opts": opts_}]}, {cd_id})
                try:
                    p = wr.Painter()
                    ctx = wr.Ctx(st, face, now)
                    wd.WIDGETS[kind]["draw"](p, (0, 0, w * fc.CELL, h * fc.CELL),
                                             face["widgets"][0]["opts"], ctx)
                    bbox = p.img.getbbox()
                    if bbox and (bbox[2] > w * fc.CELL or bbox[3] > h * fc.CELL):
                        outside += 1
                        FAILURES.append(f"wall/{kind} {w}x{h} {opts_} drew outside its cells "
                                        f"{bbox}")
                    drawn += 1
                except Exception as e:  # noqa: BLE001 -- reported as a failure
                    errors += 1
                    FAILURES.append(f"wall/{kind} {w}x{h} {opts_}: {type(e).__name__}: {e}")
                finally:
                    st.weather = saved
    check("wall/widgets draw", errors == 0, f"{errors} raised")
    check("wall/widgets stay in their cells", outside == 0, f"{outside} spilled")
    print(f"  {drawn} widget layouts drawn, every size each widget allows")

    for key in fc.TEMPLATES:
        face = fc.from_template(key)
        check(f"wall/template {key} is valid",
              face is not None and len(face["widgets"]) == len(fc.TEMPLATES[key][1]), face)
    migrated = fc.from_v1({"clock_enabled": True, "clock_style": "minimal",
                           "weather_enabled": True, "message_enabled": True,
                           "message_text": "HI", "countdowns": st.countdowns,
                           "faces": [{"layout": "quad", "slots": [{"kind": "time"}] * 4}]})
    check("wall/v1 screens become faces", len(migrated) == 4 + len(st.countdowns),
          [f["name"] for f in migrated])
    hostile = fc.clean_face({"widgets": [{"kind": "clock", "x": 0, "y": 0, "w": 8, "h": 4},
                                         {"kind": "date", "x": 2, "y": 2, "w": 9, "h": 9},
                                         {"kind": "nope"}], "color": "red"})
    check("wall/overlaps and junk are dropped", len(hostile["widgets"]) == 1, hostile)
    print(f"  {len(fc.TEMPLATES)} templates, v1 migration, hostile faces cleaned")

    # Every typeface and weight at the times that run widest, in the slots a
    # clock most often fills. Which digit is widest differs by face, and
    # sizing off the wrong one put AM/PM off the edge of the panel.
    from app.wall import type as tp
    spilled = []
    hours = range(24) if not quick else (2, 10, 14, 23)
    for tpl in ("hero", "hero_date", "stack", "split"):
        for fam in tp.FAMILY_KEYS:
            for wt in tp.WEIGHT_KEYS:
                face = fc.from_template(tpl)
                clock_w = face["widgets"][0]
                clock_w["opts"].update(font=fam, weight=wt, seconds=True)
                x0, y0 = clock_w["x"] * fc.CELL, clock_w["y"] * fc.CELL
                x1, y1 = x0 + clock_w["w"] * fc.CELL, y0 + clock_w["h"] * fc.CELL
                for hour in hours:
                    for minute in (0, 47, 58):
                        t = datetime.datetime(2026, 11, 3, hour, minute, 58).astimezone()
                        p = wr.Painter()
                        wd.draw_clock(p, (x0, y0, x1 - x0, y1 - y0), clock_w["opts"],
                                      wr.Ctx(st, face, t))
                        bb = p.img.getbbox()
                        if bb and (bb[0] < x0 or bb[1] < y0 or bb[2] > x1 or bb[3] > y1):
                            spilled.append(f"{tpl}/{fam}/{wt} {t:%H:%M}")
    check("wall/clocks fit at every time", not spilled, spilled[:5])

    # Clock designs: every design, both formats, with and without seconds,
    # across the day -- nothing raises and nothing leaves the panel.
    from app.wall import designs as dz
    from app.wall import settings as ws
    bad = []
    for key in dz.DESIGNS:
        for h24 in (False, True):
            for secs in (False, True):
                for hour in hours:
                    for minute in (0, 47, 58):
                        t = datetime.datetime(2026, 9, 30, hour, minute, 58).astimezone()
                        face = ws.build(ws.clean({"design": key, "hour24": h24, "seconds": secs}), [])[0]
                        try:
                            p = wr.compose(face, st, t)
                            if p.img.getbbox() is None:
                                bad.append(f"{key} {t:%H:%M} drew nothing")
                        except Exception as e:  # noqa: BLE001 -- reported as a failure
                            bad.append(f"{key} {t:%H:%M}: {type(e).__name__}: {e}")
    check("wall/designs draw at every time", not bad, bad[:5])

    s0 = ws.clean({"design": "nope", "color": "-F0000", "show": {"weather": 1, "x": True},
                   "message": 7, "team": "nfl:"})
    check("wall/settings drop junk", s0["design"] == dz.DEFAULT and s0["color"] == "#FFFFFF"
          and s0["show"]["weather"] is True and "x" not in s0["show"] and s0["team"] == "", s0)
    on = ws.clean({"show": {k: True for k in ws.EXTRAS}, "message": "Hi", "team": "nfl:CLE"})
    built = [f["id"] for f in ws.build(on, st.countdowns)]
    check("wall/extras become screens, clock first",
          built[0] == "clock" and {"weather", "calendar", "message", "team"} <= set(built)
          and sum(i.startswith("cd-") for i in built) == len(st.countdowns), built)
    check("wall/empty message and no team add no screen",
          [f["id"] for f in ws.build(ws.clean({"show": {"message": True, "team": True}}), [])]
          == ["clock"])
    old = [fc.from_template("agenda"), fc.from_template("hero")]
    old[1]["widgets"][0]["opts"].update(style="segment", hour24=True)
    m = ws.from_faces(old)
    check("wall/old faces carry across", m["design"] == "retro" and m["hour24"]
          and m["show"]["weather"] and m["show"]["calendar"], m)

    mine = fc.from_template("trio", "Mine")
    built = ws.build(ws.default(), [], [mine, {**fc.from_template("hero"), "id": "clock"}])
    check("wall/own faces follow the clock, built ids can't be faked",
          [f["id"] for f in built] == ["clock", mine["id"]], [f["id"] for f in built])
    from app.state import AppState
    app_state = AppState()
    app_state.apply({"wall_faces": [fc.from_template("agenda", "Today")]})
    check("wall/faces from before designs are kept, switched off",
          len(app_state.wall_custom) == 1 and not app_state.wall_custom[0]["active"]
          and app_state.wall["show"]["calendar"], app_state.wall_custom)
    check("wall/clock can't be overwritten as a face",
          app_state.save_wall_face({**fc.from_template("hero"), "id": "clock"}) is None)
    dial = ws.build(ws.clean({"design": "analog", "dial_time": True}), [])[0]
    check("wall/analog digital time draws",
          wr.compose(dial, st, now).img.getbbox() is not None)

    # Finals get their own screen; every sport's must stay on the panel. Drawn
    # through the real DrawText, which on the Pi only takes a real canvas --
    # so, like the RENDER section, this runs on the laptop (or emulated).
    from app.render import final_bug
    from app.sources.base import FINAL
    finals = 0
    for sport, a, h, period in ((("nfl", "BAL", "BUF", "F/OT"), ("mlb", "CLE", "NYY", "F/10"),
                                 ("cfb", "MICH", "OSU", "F")) if EMULATE else ()):
        g = Game("f", sport, Team(a, 10), Team(h, 36), state=FINAL, period=period,
                 start_utc="2026-11-02T18:00:00Z", detail={"rank_away": 5})
        canvas = _BoundsCanvas()
        final_bug.draw(canvas, g)
        finals += 1
        check(f"wall/final {sport} stays on the panel", not canvas.outside, canvas.outside[:3])
    print(f"  clocks at {len(hours) * 3} times in every face and weight; {finals} final screens")

    if quick:
        return
    pi_factor = 15
    busiest = fc.from_template("modular")
    busiest["widgets"][3]["opts"]["team"] = "nfl:CLE"
    start = time.perf_counter()
    for _ in range(20):
        wr.compose(busiest, st, now)
    compose_ms = (time.perf_counter() - start) / 20 * 1000
    canvas = NullCanvas()
    wr._set_image = False
    wr.draw(canvas, busiest, st)
    start = time.perf_counter()
    for _ in range(200):
        wr.draw(canvas, busiest, st)
    blit_ms = (time.perf_counter() - start) / 200 * 1000
    print(f"  compose a face  {compose_ms:6.3f} ms   ~{compose_ms * pi_factor:5.1f} ms on a Pi"
          "  (once a second at most)")
    print(f"  show a face     {blit_ms:6.3f} ms   ~{blit_ms * pi_factor:5.1f} ms on a Pi"
          "  (every frame)")
    check("wall/blit fits 30fps", blit_ms * pi_factor < 1000 / 30 * 0.6,
          f"~{blit_ms * pi_factor:.1f} ms a frame")


# -- assets -----------------------------------------------------------------


def check_wifi_watch():
    """The watcher reads the link from the kernel and runs nmcli only when the
    link changes: every nmcli run dims a Pi 3's panel, and it used to run
    three every ten seconds."""
    section("WI-FI WATCHER")
    from app import wifi
    names = ("available", "_run", "status", "known", "_link", "_wifi_device", "RECHECK_SECONDS")
    saved = {n: getattr(wifi, n) for n in names}
    saved_join = wifi._last_join
    full = {"n": 0, "online": True}
    link = {"v": ("up", "192.168.1.23")}

    def status():
        full["n"] += 1
        return {"supported": True, "online": full["online"], "hotspot": False, "ssid": "Home",
                "ip": link["v"][1], "joining": False, "last_join": None, "just_joined": None}

    class Stop:
        def __init__(self, passes):
            self.left = passes
        def is_set(self):
            return self.left <= 0
        def wait(self, _secs):
            self.left -= 1

    class State:
        def __init__(self):
            self.seen = []
        def set_network(self, net):
            self.seen.append(net)

    def passes(n, during=None):
        full["n"] = 0
        st, stop = State(), Stop(n)
        if during:
            real_wait = stop.wait
            def wait(secs):
                during(n - stop.left)
                real_wait(secs)
            stop.wait = wait
        wifi.watch(st, stop, grace=10**6)
        return full["n"] - 1, st   # minus the one-off check before the loop

    try:
        wifi.available = lambda: True
        wifi._run = lambda args, timeout=None: (True, "")
        wifi.status = status
        wifi.known = lambda fresh=False: ["Home"]
        wifi._link = lambda dev: link["v"]
        wifi._wifi_device = lambda: "wlan0"
        wifi._last_join = None

        n, st = passes(6)
        check("wifi watch/steady link: one nmcli check for six passes", n == 1, n)
        check("wifi watch/steady link: every pass still reports online",
              len(st.seen) == 6 and all(x["online"] and x["ssid"] == "Home" for x in st.seen), st.seen)

        def change(i):
            if i == 3:
                link["v"] = ("up", "192.168.1.99")
        n, st = passes(6, change)
        check("wifi watch/address changes: checked again at once", n == 2 and st.seen[-1]["ip"] == "192.168.1.99", n)

        def drop(i):
            if i == 2:
                link["v"] = ("dormant", None)
                full["online"] = False
        n, _ = passes(5, drop)
        # Up for three passes (one check), then down for two (a check each).
        check("wifi watch/link drops: checked at once, and every pass while down", n == 3, n)
        full["online"] = True
        link["v"] = ("up", "192.168.1.23")

        def joined(i):
            if i == 2:
                wifi._record("Home-Guest", True, "joined")
        n, _ = passes(5, joined)
        check("wifi watch/a join finishes: checked again, even with the same address", n == 2, n)

        wifi.RECHECK_SECONDS = 0
        n, _ = passes(4)
        check("wifi watch/recheck interval: a full check once it's up", n == 4, n)

        wifi._link = lambda dev: None
        wifi.RECHECK_SECONDS = saved["RECHECK_SECONDS"]
        n, _ = passes(4)
        check("wifi watch/link unreadable: falls back to nmcli every pass", n == 4, n)

        check("wifi watch/known-networks cache is a backstop, not a poll",
              saved and wifi.KNOWN_CACHE_SECONDS >= 600, wifi.KNOWN_CACHE_SECONDS)
    finally:
        for n_, v in saved.items():
            setattr(wifi, n_, v)
        wifi._last_join = saved_join


def check_hotspot():
    """The setup hotspot is an OPEN 2.4 GHz network anything can join, never
    comes back by itself on boot, and a Pi whose NetworkManager won't make an
    open one still gets a hotspot -- with the panel showing its password."""
    section("HOTSPOT")
    from app import wifi
    calls = []
    saved = (wifi._run, wifi.available, wifi.status, wifi._list_networks, wifi._wifi_device)
    refuse = set()

    def fake(args, timeout=None):
        calls.append(args)
        if args[:2] == ["connection", "add"] and ("extras" in refuse and "802-11-wireless.band" in args
                                                   or "all" in refuse):
            return False, "refused"
        return True, ""
    try:
        wifi.available = lambda: True
        wifi.status = lambda: {"hotspot": False}
        wifi._list_networks = lambda rescan: []
        wifi._wifi_device = lambda: "wlan0"
        wifi._run = fake
        ok, _ = wifi.start_hotspot()
        add = next((c for c in calls if c[:2] == ["connection", "add"]), [])
        opts = dict(zip(add[2::2], add[3::2]))
        check("hotspot/open, 2.4 GHz, never autoconnects",
              ok and not any(k.startswith(("wifi-sec", "802-11-wireless-security")) for k in opts)
              and opts.get("802-11-wireless.band") == "bg"
              and opts.get("connection.autoconnect") == "no"
              and wifi.hotspot_password() is None, opts)
        check("hotspot/raised after it's built", ["connection", "up", wifi.HOTSPOT_NAME] in calls)
        calls.clear()
        refuse.add("extras")
        ok, _ = wifi.start_hotspot()
        check("hotspot/still open on an older NetworkManager",
              ok and wifi.hotspot_password() is None
              and not any(c[:3] == ["device", "wifi", "hotspot"] for c in calls), calls)
        calls.clear()
        refuse.add("all")
        ok, _ = wifi.start_hotspot()
        check("hotspot/falls back to one with a password, and says so",
              ok and wifi.hotspot_password() == wifi.FALLBACK_PASSWORD
              and any(c[:3] == ["device", "wifi", "hotspot"] for c in calls), calls)
    finally:
        (wifi._run, wifi.available, wifi.status, wifi._list_networks, wifi._wifi_device) = saved
        wifi._hotspot_password = None

    # Joining: a WPA2/WPA3 network is joined as WPA2 (the Pi's chip fails
    # WPA3), and a failed join never deletes a saved network that worked.
    def join_case(join_ok, security="WPA2 WPA3"):
        profiles = {"Home": "Home"}   # name -> ssid: the working saved one
        log = []

        def nm(args, timeout=None):
            log.append(args)
            if args[:2] == ["connection", "add"]:
                profiles[args[args.index("con-name") + 1]] = args[args.index("ssid") + 1]
            elif args[:3] == ["connection", "delete", "id"]:
                profiles.pop(args[3], None)
            elif args[:3] == ["connection", "modify", "id"] and "connection.id" in args:
                profiles[args[-1]] = profiles.pop(args[3])
            elif args[:3] == ["connection", "up", "id"] and args[3].endswith("(new)"):
                return join_ok, "" if join_ok else "Error: Secrets were required, but not provided."
            return True, ""
        online = {"v": False}
        wifi._run = nm
        wifi.stop_hotspot = lambda: True
        wifi.start_hotspot = lambda: (log.append(["HOTSPOT"]), (True, ""))[1]
        wifi._await_network = lambda ssid, timeout=0: {"ssid": ssid, "security": security,
                                                        "signal": 70, "secured": True}
        wifi._saved_profiles = lambda: list(profiles)
        wifi._ssid_of = lambda name: profiles.get(name, name)
        wifi._wait_online = lambda timeout=0: join_ok or online["v"]
        wifi.status = lambda: {"ssid": "Home", "online": online["v"], "hotspot": False}
        wifi._wifi_device = lambda: "wlan0"
        ok, why = wifi._connect("Home", "right-password")
        return ok, why, profiles, log
    saved_more = (wifi._run, wifi.stop_hotspot, wifi.start_hotspot, wifi._await_network,
                  wifi._saved_profiles, wifi._ssid_of, wifi._wait_online, wifi.status,
                  wifi._wifi_device)
    try:
        ok, why, profiles, log = join_case(True)
        add = next(c for c in log if c[:2] == ["connection", "add"])
        check("wifi/WPA2-WPA3 network joined as WPA2",
              ok and add[add.index("wifi-sec.key-mgmt") + 1] == "wpa-psk", add)
        check("wifi/new password replaces the saved one", list(profiles) == ["Home"], profiles)
        ok, why, profiles, log = join_case(False)
        check("wifi/failed join keeps the network that worked",
              not ok and "Home" in profiles and "Home (new)" not in profiles, profiles)
        check("wifi/failed join says the password didn't work", "didn't work" in why, why)
        ok, why, profiles, log = join_case(False, security="WPA3")
        check("wifi/WPA3-only failure says WPA3, not wrong password",
              not ok and "WPA3 only" in why and "WPA2/WPA3" in why, why)
        from app.render import setup_screen as ss
        check("wifi/panel says NEEDS WPA2 for WPA3-only", ss._reason(why) == "NEEDS WPA2",
              ss._reason(why))
    finally:
        (wifi._run, wifi.stop_hotspot, wifi.start_hotspot, wifi._await_network,
         wifi._saved_profiles, wifi._ssid_of, wifi._wait_online, wifi.status,
         wifi._wifi_device) = saved_more
        wifi._forget_known_cache()

    # After a join the panel says where to find it, and stops once the app
    # has found it -- not five minutes later regardless.
    saved_join = wifi._last_join
    try:
        wifi._record("Home", True, "Joined Home.")
        shown_before = wifi._just_joined() is not None
        wifi.found()
        check("wifi/CONNECTED screen ends once the app finds the panel",
              shown_before and wifi._just_joined() is None, wifi._last_join)
        wifi._record("Home", False, "The password for Home didn't work.")
        wifi.found()
        check("wifi/a failed join's report isn't cleared by found()",
              wifi.last_join() is not None and not wifi._last_join.get("found"), wifi._last_join)
    finally:
        wifi._last_join = saved_join

    from app.render import setup_screen
    for pw, want in ((None, "NO PASSWORD"), ("scoreboard", "PW scoreboard")):
        shown = []
        real_fill = setup_screen.bigtext.fill
        setup_screen.bigtext.fill = lambda canvas, text, box, color: shown.append(text)
        try:
            setup_screen.draw_no_wifi(NullCanvas(), wifi.HOTSPOT_SSID, pw, wifi.HOTSPOT_URL)
        finally:
            setup_screen.bigtext.fill = real_fill
        check(f"hotspot/panel says {want}", want in shown and "SPORTSBUG SETUP" in shown, shown)


def check_assets():
    section("ASSETS")
    missing = [f"{n}.bdf" for n in bigtext.LADDER
               if not os.path.exists(os.path.join(FONT_DIR, f"{n}.bdf"))]
    check("assets/fonts", not missing, f"missing: {missing}")
    for name in bigtext.LADDER:
        glyphs = bigtext._font(name)["glyphs"]
        check(f"assets/{name} digits", all(ord(c) in glyphs for c in "0123456789:APM"),
              "missing characters the clock needs")

    from app.render import logos
    counts = {s: logos.available(s) for s in config.SPORTS}
    check("assets/logos", all(v > 0 for v in counts.values()), f"{counts}")
    print(f"  {len(bigtext.LADDER)} fonts, logos: " +
          ", ".join(f"{k} {v}" for k, v in counts.items()))


# -- idle frames ------------------------------------------------------------

def check_idle():
    """A still screen is drawn once, not 30 times a second -- see
    main._idle_key. What changes the picture must change the key."""
    section("IDLE FRAMES")
    from unittest import mock
    from app import main as m
    st = AppState()
    g1, g2 = object(), object()
    with mock.patch("time.time", return_value=1000.2):
        a = m._idle_key(("game:1", "game", g1), st)
        same = m._idle_key(("game:1", "game", g1), st)
        polled = m._idle_key(("game:1", "game", g2), st)
        other = m._idle_key(("game:2", "game", g1), st)
    with mock.patch("time.time", return_value=1001.0):
        later = m._idle_key(("game:1", "game", g1), st)
    check("idle/an unchanged screen is skipped", a == same, "")
    check("idle/new data, another screen or a new second redraws",
          len({a, polled, other, later}) == 4, "")
    st.brightness = st.brightness - 1 if st.brightness > 1 else 2
    with mock.patch("time.time", return_value=1000.2):
        check("idle/a brightness change redraws",
              m._idle_key(("game:1", "game", g1), st) != a, "")


# -- weeks and rotation -----------------------------------------------------

def check_weeks():
    """Football moves on to next week once its last game is over, and the
    rotation's scores / upcoming / "only my teams" rules."""
    section("WEEKS AND ROTATION")
    from unittest import mock
    from app.sources import nfl
    from app.sources.base import Game, Team, PRE, LIVE, FINAL

    cal = [{"value": 2, "entries": [{"value": w, "label": f"Week {w}"} for w in (12, 13, 14)]}]

    def board(week, states, kick="2026-12-08T01:15Z"):
        return {"season": {"year": 2026, "type": 2}, "week": {"number": week},
                "leagues": [{"calendar": cal}],
                "events": [{"id": f"{week}-{i}", "date": kick,
                            "status": {"type": {"state": st}}} for i, st in enumerate(states)]}

    asked = []

    def fake(boards):
        def get(session, url, params):
            asked.append(dict(params))
            return boards(params)
        return get

    current = {"data": board(13, ["post", "in"])}
    with mock.patch.object(nfl, "get_json", fake(
            lambda p: board(p["week"], ["pre"]) if "week" in p else current["data"])):
        roller = nfl.WeekRoller(None, "u", {})
        with mock.patch("time.time", return_value=1_796_700_000):   # MNF still on
            ev = roller.events()
        check("weeks/a game still on keeps this week", len(ev) == 2 and not roller.rolled, "")
        current["data"] = board(13, ["post", "post"], kick="2026-12-08T01:15Z")
        t_end = 1_796_706_000                                        # just after the final
        with mock.patch("time.time", return_value=t_end):
            ev = roller.events()
        check("weeks/the final stays up through the grace period",
              not roller.rolled and ev[0]["id"].startswith("13-"), "")
        with mock.patch("time.time", return_value=t_end + nfl.ROLL_GRACE_SECONDS + 1):
            ev = roller.events()
        check("weeks/then next week's matchups", roller.rolled and ev[0]["id"].startswith("14-"),
              str([e["id"] for e in ev]))
        check("weeks/last week is the week that just finished",
              [e["id"] for e in roller.previous()] == ["13-0", "13-1"], "")
        current["data"] = board(14, ["pre"])
        with mock.patch("time.time", return_value=t_end + 10**6):
            roller._finished_at = 0
            roller.events()
        check("weeks/ESPN catching up ends the roll", not roller.rolled, "")
    late = board(13, ["post"], kick="2026-12-01T01:15Z")
    with mock.patch.object(nfl, "get_json", fake(
            lambda p: board(p["week"], ["pre"]) if "week" in p else late)):
        roller = nfl.WeekRoller(None, "u", {})
        with mock.patch("time.time", return_value=1_796_706_000):
            roller.events()
        check("weeks/a restart long after the week rolls at once", roller.rolled, "")
    last = board(14, ["post"], kick="2026-12-01T01:15Z")
    with mock.patch.object(nfl, "get_json", fake(lambda p: last)):
        roller = nfl.WeekRoller(None, "u", {})
        roller.events()
        check("weeks/the season's last week has nowhere to roll", not roller.rolled, "")
    check("weeks/postponed counts as over",
          nfl._week_over([{"status": {"type": {"state": "post", "completed": False}}}]), "")

    st = AppState()
    st._active_sports = ["nfl"]
    st.favorites = {**st.favorites, "nfl": ["PIT"]}
    st.include_finished = False
    st.schedule_with_live = {k: False for k in st.schedule_with_live}

    def game(gid, a, h, state):
        return Game(gid, "nfl", Team(a, 7), Team(h, 3), state=state)

    def slate(*games):
        st.set_games("nfl", list(games), st.source_generation)
        return [g.id for g in st.rotation()]

    def recap(*games):
        with st._lock:
            st._recap_games["nfl"] = list(games)

    st.schedule_mode, st.recap = True, {**st.recap, "nfl": False}
    recap(game("old", "DAL", "SEA", FINAL))
    ids = slate(game("sun", "BUF", "CLE", FINAL), game("mnf", "PIT", "BAL", PRE))
    check("rotation/mid-week shows this week's scores, then what's left",
          ids == ["sun", "mnf"], str(ids))
    ids = slate(game("thu", "MIN", "NE", PRE))
    check("rotation/after the week, only next week's games", ids == ["thu"], str(ids))
    st.recap = {**st.recap, "nfl": True}
    ids = slate(game("thu", "MIN", "NE", PRE))
    check("rotation/last week's results on: scores then upcoming", ids == ["old", "thu"], str(ids))
    st.schedule_mode = False
    ids = slate(game("thu", "MIN", "NE", PRE))
    check("rotation/upcoming off: only last week's scores", ids == ["old"], str(ids))
    st.include_finished = True
    ids = slate(game("thu", "MIN", "NE", PRE))
    check("rotation/include finished never brings back upcoming games", ids == ["old"], str(ids))
    ids = slate(game("sun", "BUF", "CLE", FINAL), game("mnf", "PIT", "BAL", PRE))
    check("rotation/include finished mid-week: this week's scores", ids == ["sun"], str(ids))
    st.recap = {**st.recap, "nfl": False}

    # The Thursday night bug: with "include finished" on, a live game used to
    # rotate with the whole week's schedule. Live means live -- upcoming games
    # only with "keep showing upcoming games during live games".
    st.schedule_mode = True
    ids = slate(game("tnf", "MIN", "NE", LIVE), game("sun1", "BUF", "CLE", PRE),
                game("sun2", "KC", "DEN", PRE))
    check("rotation/include finished on, one game live: just that game", ids == ["tnf"], str(ids))
    ids = slate(game("early", "BUF", "CLE", FINAL), game("late", "KC", "DEN", LIVE),
                game("snf", "PIT", "BAL", PRE))
    check("rotation/include finished on during a live game: finals and live, not upcoming",
          ids == ["early", "late"], str(ids))
    st.schedule_with_live = {**st.schedule_with_live, "nfl": True}
    ids = slate(game("tnf", "MIN", "NE", LIVE), game("sun1", "BUF", "CLE", PRE))
    check("rotation/upcoming during live games still works", ids == ["tnf", "sun1"], str(ids))
    st.schedule_with_live = {**st.schedule_with_live, "nfl": False}
    st.include_finished = False
    ids = slate(game("early", "BUF", "CLE", FINAL), game("late", "KC", "DEN", LIVE),
                game("snf", "PIT", "BAL", PRE))
    check("rotation/a live game alone when both are off", ids == ["late"], str(ids))
    st.schedule_mode, st.recap = True, {**st.recap, "nfl": False}

    st.favorites_only = {**st.favorites_only, "nfl": True}
    ids = slate(game("a", "PIT", "BAL", LIVE), game("b", "BUF", "CLE", LIVE),
                game("c", "KC", "DEN", PRE))
    check("rotation/only my teams: a favourite on shows just that", ids == ["a"], str(ids))
    ids = slate(game("b", "BUF", "CLE", LIVE), game("c", "PIT", "DEN", PRE))
    check("rotation/only my teams: no favourite on, the live games show", ids == ["b"], str(ids))
    ids = slate(game("c", "PIT", "DEN", PRE), game("d", "KC", "LV", PRE))
    check("rotation/only my teams: upcoming narrows to them", ids == ["c"], str(ids))
    ids = slate(game("d", "KC", "LV", PRE))
    check("rotation/only my teams on a bye: the rest still show", ids == ["d"], str(ids))


# -- nba --------------------------------------------------------------------

def check_nba():
    """Basketball: lead-change alerts instead of one per basket, the box-score
    parser, and props flowing through the same path as baseball's."""
    section("NBA")
    from app import main as m
    from app.bet_events import BetEventDetector as BetDetector
    from app.bets import Bet, OVER, UNDER, HIT, BUSTED
    from app.events import EventDetector
    from app.moments import MomentAssembler
    from app.sources.base import Game, Team, LIVE, FINAL
    from app.sources import nba, nba_stats
    from app.render import nba_bug, final_bug

    def game(a, h, q, state=LIVE):
        return Game("n1", "nba", Team("BOS", a, name="Celtics"), Team("NY", h, name="Knicks"),
                    state=state, period="4TH", detail={"period_num": q, "clock": "1:02"})

    det = EventDetector()
    fired = []
    for a, h, q in [(50, 48, 2), (52, 55, 3), (70, 70, 4), (72, 70, 4), (74, 70, 4),
                    (74, 76, 4), (80, 79, 5)]:
        fired += [(e.team.abbrev, e.label) for e in det.detect([game(a, h, q)])]
    check("nba/alerts only on a crunch-time lead change",
          fired == [("BOS", "TAKES LEAD"), ("NY", "TAKES LEAD"), ("BOS", "TAKES LEAD")], fired)

    check("nba/period labels",
          [nba._period(s) for s in (
              {"period": 2, "type": {"state": "in", "name": "STATUS_HALFTIME"}},
              {"period": 5, "type": {"state": "in"}},
              {"period": 6, "type": {"state": "post"}},
              {"period": 3, "type": {"state": "in", "name": "STATUS_END_PERIOD"}})]
          == ["HALF", "OT", "F/2OT", "END 3"], "")

    summary = {"boxscore": {"players": [{"team": {"abbreviation": "GS"}, "statistics": [{
        "keys": ["minutes", "points", "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
                 "rebounds", "assists", "steals", "blocks", "turnovers"],
        "athletes": [
            {"athlete": {"id": "1", "displayName": "A"}, "stats": ["30", "27", "5-9", "11", "4", "1", "0", "2"]},
            {"athlete": {"id": "2", "displayName": "B"}, "stats": [], "didNotPlay": True},
            {"athlete": {"id": "3", "displayName": "C"}, "stats": ["--", "--", "--", "--", "--", "--", "--", "--"]},
        ]}]}]}}
    one = nba_stats.player_stats(summary, "1")
    check("nba/box score parses", one.get("points") == 27 and one.get("threes") == 5
          and one.get("pts_reb_ast") == 42 and one.get("double_double") == 1
          and one.get("triple_double") == 0, one)
    check("nba/no line is absent, not zero",
          nba_stats.player_stats(summary, "2") == {} and "points" not in
          nba_stats.player_stats(summary, "3"), "")

    # Props through main's box-score path, exactly as baseball's go.
    state = AppState()
    state.persist = lambda: None
    state.set_active_sports(["nba"])
    values = {"pts": 20.0}

    class Tracker:
        def progress(self, book, games, sport=None):
            from app.bets import evaluate
            final = {g.id: g.state == FINAL for g in games}
            return [evaluate(b, values.get(b.player_id), final.get(b.game_id, False))
                    for b in book.bets if b.sport == sport]

    pts = state.bets.add(Bet("nba", "n1", "pts", "Jalen Brunson", "NY", "points",
                             "Points", OVER, 25.0))
    und = state.bets.add(Bet("nba", "n1", "und", "Mitchell Robinson", "NY", "turnovers",
                             "Turnovers", UNDER, 1.0))
    values["und"] = 1.0
    asm, bd, by_bet = MomentAssembler(), BetDetector(), {}
    run = lambda: m._box_bets(state, Tracker(), bd, asm, [game(70, 70, 4)], by_bet,
                              time.time(), "nba")
    run()
    values.update(pts=26.0, und=2.0)
    run()
    statuses = {p.bet.id: p.status for p in state.bet_progress}
    check("nba/props settle through the box-score path",
          statuses == {pts.id: HIT, und.id: BUSTED}, statuses)
    check("nba/a hit queues a card", len(asm) > 0, "no moment queued")

    # Progress pace: every point, or only past 25/50/75% of the goal.
    from app.bet_events import PACE_KEY, PROGRESS
    def cards(pace, steps, goal=20.0, direction=OVER):
        book = state.bets.__class__()
        b = book.add(Bet("nba", "n1", "p", "X", "NY", "points", "Points", direction, goal))
        d, seen = BetDetector(), []
        for v in steps:
            seen += [(e.kind, e.progress.value) for e in
                     d.detect([evaluate(b, v, False)], book, styles={PACE_KEY: pace})]
        return seen
    from app.bets import evaluate
    every = cards("every", [0, 2, 4, 6, 9, 11, 16, 20])
    miles = cards("milestones", [0, 2, 4, 6, 9, 11, 16, 20])
    check("nba/progress every change", len(every) == 7, every)
    check("nba/progress at milestones only",
          [v for k, v in miles if k == PROGRESS] == [6, 11, 16] and miles[-1][0] != PROGRESS, miles)
    bust = cards("milestones", [0, 1, 3], goal=2.0, direction=UNDER)
    check("nba/a busted under always shows", bust and bust[-1][1] == 3, bust)

    if EMULATE:
        raised = []
        for g in (game(112, 108, 4), game(121, 118, 5, FINAL), game(0, 0, 0, "pre")):
            g.away = Team("UTAH", g.away.score, name="Jazz")
            for fn in (nba_bug.draw, final_bug.draw):
                c = StrictCanvas()
                try:
                    fn(c, g)
                except Exception as e:  # noqa: BLE001 -- reported as a failure
                    raised.append(f"{g.state}: {type(e).__name__}: {e}")
                if c.escaped or c.floats:
                    raised.append(f"{g.state}: drew outside the panel or with floats")
        check("nba/three-digit scores and UTAH draw cleanly", not raised, raised[:3])


# -- demo -------------------------------------------------------------------

def check_demo():
    """The scripted demo (app/demo.py): right order, and nothing left behind."""
    section("DEMO")
    from app import demo
    from app.alerts import AlertQueue
    from app.bets import Bet, OVER
    from app.main import build_screens
    from app.state import AppState

    state, queue = AppState(), AlertQueue()
    writes = []
    state.persist = lambda: writes.append(1)
    state.bets.add(Bet("nfl", "real", "p", "REAL", "PIT", "rec", "Receptions", OVER, 4.0))
    before = {"bets": state.bets, "sports": state.active_sports,
              "rotate": state.rotate_seconds, "life": state.lifestyle_mode,
              "rot": state.bets_in_rotation, "pin": state.pinned_id,
              "alerts": state.alerts_enabled, "cfb": list(state.cfb_filters),
              "favonly": dict(state.favorites_only)}

    # Run the script with every wait skipped, recording what each step pushed
    # and what the panel would have been showing at the time.
    holds = (demo.ROTATE_SECONDS, demo.GAP_SECONDS, demo.OPENING_SECONDS,
             demo.CLOSING_SECONDS)
    wait = demo._stop.wait
    push = queue.push_moment
    kinds, screens = [], []
    demo.GAP_SECONDS = demo.OPENING_SECONDS = demo.CLOSING_SECONDS = 0.0
    demo._stop.wait = lambda t=None: False
    queue.push_moment = lambda m: (kinds.append([type(c).__name__ for c in m.cards]),
                                   screens.append([s[1] for s in build_screens(state)]),
                                   push(m))[2]
    try:
        demo.start(state, queue)
        demo._thread.join(10)
    finally:
        queue.push_moment = push
        demo._stop.wait = wait
        (demo.ROTATE_SECONDS, demo.GAP_SECONDS, demo.OPENING_SECONDS,
         demo.CLOSING_SECONDS) = holds

    flat = [k for cards in kinds for k in cards]
    check("demo/order", flat == ["Event", "Event", "FantasyEvent", "FantasyEvent",
                                "BetEvent", "BetEvent", "BetEvent", "BetEvent", "BetEvent"],
          f"scores, then fantasy, then the parlay -- got {flat}")
    check("demo/parlay finishes together", len(kinds[-1]) == 3,
          "the last two legs and the ticket belong in one moment, back to back")
    check("demo/three games and a parlay on screen",
          screens and screens[0].count("game") == 3 and "parlay" in screens[0],
          f"rotation during the run: {screens[0] if screens else None}")

    check("demo/games handed back", state._demo_games is None and state.games == [], "")
    check("demo/bets handed back", state.bets is before["bets"], "")
    check("demo/settings handed back",
          (state.active_sports == before["sports"]
           and state.rotate_seconds == before["rotate"]
           and state.lifestyle_mode == before["life"]
           and state.bets_in_rotation == before["rot"]
           and state.pinned_id == before["pin"]
           and state.alerts_enabled == before["alerts"]
           and state.cfb_filters == before["cfb"]
           and state.favorites_only == before["favonly"]), "")
    check("demo/nothing written to config", not writes,
          "a two-minute demo must not make its bets and settings permanent")
    check("demo/flags cleared",
          not state.demo_running and not state.demo_step and not demo.running(), "")
    print(f"  {len(flat)} cards over {len(kinds)} moments, "
          f"~{round(demo.seconds())}s end to end")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="skip the slower render and timing sweeps")
    args = parser.parse_args()

    print(f"driving: {describe()}")
    check_settings()
    check_config()
    check_render(quick=args.quick)
    check_alerts()
    check_containment()
    check_demo()
    if not args.quick:
        check_budget()
    check_wall(quick=args.quick)
    check_idle()
    check_weeks()
    check_nba()
    check_hotspot()
    check_wifi_watch()
    check_assets()

    print()
    if FAILURES:
        print(f"\033[31m{len(FAILURES)} of {CHECKS} checks FAILED\033[0m")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print(f"\033[32mall {CHECKS} checks passed\033[0m")
    return 0


if __name__ == "__main__":
    sys.exit(main())
