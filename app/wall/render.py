"""Draw a face: compose it once per tick, copy the result every frame.

The render loop runs at 30fps but a face changes once a minute -- once a
second with a seconds hand. Composing it costs a few milliseconds on a Pi
Zero, so it's done only when something on it could have changed, and every
other frame just copies the finished pixels.
"""

import datetime
import io
import json
import time

from . import faces as fc
from . import type as tp
from . import widgets as wd
from .paint import Painter


class Ctx:
    """Everything a widget may read, gathered once per compose."""

    def __init__(self, state, face, now=None):
        self.state = state
        self.now = now or datetime.datetime.now().astimezone()
        self.main = wd.parse_color(face.get("color"), (255, 255, 255))
        accent = wd.parse_color(face.get("accent"))
        # No accent chosen: a quieter version of the main colour, nudged
        # toward neutral so it reads as "secondary" rather than "dimmer".
        self.accent = accent or tuple(round(c * 0.6 + g * 0.24)
                                      for c, g in zip(self.main, wd.GREY))
        self.highlight = wd.parse_color(face.get("highlight"), (255, 90, 60))
        self.weather = getattr(state, "weather", None)
        self.has_location = getattr(state, "weather_lat", None) is not None
        self._countdowns = {c["id"]: c for c in getattr(state, "countdowns", []) or []}

    def countdown(self, cid):
        return self._countdowns.get(cid) if cid else None

    def games(self, sport):
        getter = getattr(self.state, "games_for_sport", None)
        return getter(sport) if getter else []


def compose(face: dict, state, now=None) -> Painter:
    p = Painter()
    ctx = Ctx(state, face, now)
    for w in face.get("widgets") or []:
        spec = wd.WIDGETS.get(w.get("kind"))
        if spec is None:
            continue
        box = (w["x"] * fc.CELL, w["y"] * fc.CELL, w["w"] * fc.CELL, w["h"] * fc.CELL)
        try:
            spec["draw"](p, box, w.get("opts") or {}, ctx)
        except Exception as e:  # noqa: BLE001 -- one widget must not blank the face
            # One widget failing must not blank the face, or the panel.
            _report(f"wall: {w.get('kind')} failed: {type(e).__name__}: {e}")
    return p


REPORT_EVERY = 600.0
_reported: dict = {}


def _report(msg: str) -> None:
    """Print `msg`, but the same message at most once per REPORT_EVERY.

    A face is recomposed every second when it shows seconds, so a widget
    that fails on some lasting condition (a feed field gone missing for the
    day) would otherwise write the same line to the journal 86,400 times.
    """
    now = time.monotonic()
    if now - _reported.get(msg, -REPORT_EVERY) < REPORT_EVERY:
        return
    if len(_reported) > 64:
        _reported.clear()   # bounded: messages carry data, so they vary
    _reported[msg] = now
    print(msg, flush=True)


def _tick(face, state) -> int:
    ctx = Ctx(state, face)
    gran = min([wd.granularity(w["kind"], w.get("opts") or {}, ctx)
                for w in face.get("widgets") or []] or [60])
    return int(time.time() // gran)


def _data_key(face, state):
    """The parts of state a face's picture depends on, beyond the clock."""
    kinds = {w["kind"] for w in face.get("widgets") or []}
    key = []
    if "weather" in kinds:
        key.append((getattr(state, "weather_fetched_at", 0),
                    getattr(state, "weather_lat", None)))
    if "countdown" in kinds:
        key.append(json.dumps(getattr(state, "countdowns", []), sort_keys=True))
    if "team" in kinds:
        for w in face["widgets"]:
            if w["kind"] != "team":
                continue
            sport, abbrev = wd.team_ref(w["opts"].get("team"))
            for g in state.games_for_sport(sport) if hasattr(state, "games_for_sport") else []:
                if abbrev in (g.away.abbrev, g.home.abbrev):
                    key.append((g.id, g.state, g.away.score, g.home.score, g.period,
                                (g.detail or {}).get("clock")))
    return tuple(key)


_cache: dict = {}


def frame(face: dict, state):
    """(image, lit pixels) for `face` right now, recomposed only when due."""
    ident = face.get("id") or "preview"
    key = (json.dumps(face, sort_keys=True), _tick(face, state), _data_key(face, state))
    hit = _cache.get(ident)
    if hit and hit[0] == key:
        return hit[1], hit[2]
    p = compose(face, state)
    lit = p.lit()
    if len(_cache) > 32:
        _cache.clear()
    _cache[ident] = (key, p.img, lit)
    return p.img, lit


def tag(face: dict, state) -> str:
    """A short name for the picture `face` would show right now. The same
    tag means the same picture, so the control center can skip downloading
    and redrawing it -- and the Pi can skip encoding it."""
    return format(hash((json.dumps(face, sort_keys=True), _tick(face, state),
                        _data_key(face, state))) & 0xFFFFFFFF, "x")


_set_image = None   # decided on first use: the C fast path, or pixel by pixel


def draw(canvas, face: dict, state) -> None:
    global _set_image
    img, lit = frame(face, state)
    if _set_image is None:
        from ..matrix import EMULATE
        _set_image = (not EMULATE) and hasattr(canvas, "SetImage")
    if _set_image:
        try:
            canvas.SetImage(img, 0, 0)
            return
        except Exception:  # noqa: BLE001 -- fall back to SetPixel for good
            _set_image = False
    for x, y, r, g, b in lit:
        canvas.SetPixel(x, y, r, g, b)


def png(face: dict, state, fresh: bool = False) -> bytes:
    """The face exactly as the panel would show it, 128 x 64.

    A saved face reuses the picture the panel itself last composed -- the
    control center asks for it every couple of seconds, and on a Pi Zero
    composing it again each time was wasted work. `fresh` is for a face
    being edited, which has no cached picture to reuse.
    """
    img = compose(clean(face, state), state).img if fresh else frame(face, state)[0]
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def clean(face, state):
    ids = {c["id"] for c in getattr(state, "countdowns", []) or []}
    return fc.clean_face(face, ids) or fc.from_template("hero")


def fonts_for_ui() -> list:
    return [{"key": k, "label": v["label"]} for k, v in tp.FAMILIES.items()]
