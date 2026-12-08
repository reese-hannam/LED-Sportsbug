"""Wall faces: what they're made of, the templates, and keeping them valid.

A face is a set of widgets placed on an 8 x 4 grid of 16-pixel cells -- the
panel's 128 x 64 cut into squares. Templates are just good starting
arrangements of that grid: pick one and you fill its slots; "customise
layout" unlocks the same widgets to move and resize. Both are the same data,
so switching between them never loses anything.
"""

import copy
import uuid

from ..config import SPORTS
from . import widgets as wd

COLS, ROWS, CELL = 8, 4, 16

# (label, [(x, y, w, h, default widget)])
TEMPLATES = {
    "hero": ("Big clock", [(0, 0, 8, 4, "clock")]),
    "hero_date": ("Clock and date", [(0, 0, 8, 3, "clock"), (0, 3, 8, 1, "date")]),
    "split": ("Side by side", [(0, 0, 4, 4, "clock"), (4, 0, 4, 4, "weather")]),
    "stack": ("Two rows", [(0, 0, 8, 2, "clock"), (0, 2, 8, 2, "weather")]),
    "trio": ("Big and two", [(0, 0, 5, 4, "clock"), (5, 0, 3, 2, "weather"),
                             (5, 2, 3, 2, "date")]),
    "quad": ("Four up", [(0, 0, 4, 2, "clock"), (4, 0, 4, 2, "weather"),
                         (0, 2, 4, 2, "date"), (4, 2, 4, 2, "countdown")]),
    "modular": ("Modular", [(0, 0, 8, 2, "clock"), (0, 2, 3, 2, "weather"),
                            (3, 2, 2, 2, "date"), (5, 2, 3, 2, "team")]),
    "agenda": ("Calendar", [(0, 0, 5, 4, "calendar"), (5, 0, 3, 2, "clock"),
                            (5, 2, 3, 2, "weather")]),
}

# Face colours. Chosen to stay clean on a black panel at low brightness --
# nothing navy, nothing that muddies to grey.
PALETTE = [
    ("White", "#FFFFFF"), ("Warm", "#FFE2B8"), ("Amber", "#FFB020"),
    ("Coral", "#FF6A4D"), ("Rose", "#FF7EB6"), ("Lilac", "#B79CFF"),
    ("Ice", "#8FD6FF"), ("Mint", "#5EF2B0"), ("Lime", "#C6F24E"),
]
DEFAULT_COLOR = "#FFFFFF"
DEFAULT_HIGHLIGHT = "#FF5A3C"


def _id() -> str:
    return uuid.uuid4().hex[:8]


def _hex(value, fallback=None):
    rgb = wd.parse_color(value)
    return "#{:02X}{:02X}{:02X}".format(*rgb) if rgb else fallback


def clean_widget(raw, countdown_ids=None):
    """A widget dict that's safe to draw, or None."""
    if not isinstance(raw, dict) or raw.get("kind") not in wd.WIDGETS:
        return None
    kind = raw["kind"]
    spec = wd.WIDGETS[kind]
    try:
        x, y = int(raw.get("x", 0)), int(raw.get("y", 0))
        w, h = int(raw.get("w", spec["size"][0])), int(raw.get("h", spec["size"][1]))
    except (TypeError, ValueError):
        return None
    w, h = max(1, min(COLS, w)), max(1, min(ROWS, h))
    x, y = max(0, min(COLS - w, x)), max(0, min(ROWS - h, y))

    opts = wd.defaults(kind)
    incoming = raw.get("opts") if isinstance(raw.get("opts"), dict) else {}
    for opt in spec["options"]:
        key = opt["key"]
        if key not in incoming:
            continue
        val = incoming[key]
        kind_ = opt["type"]
        if kind_ == "bool":
            opts[key] = bool(val)
        elif kind_ == "choice":
            if str(val) in {c["key"] for c in opt["choices"]}:
                opts[key] = str(val)
        elif kind_ == "color":
            opts[key] = _hex(val)
        elif kind_ == "text":
            opts[key] = str(val or "")[:200]
        elif kind_ == "countdown":
            opts[key] = val if (countdown_ids is None or val in countdown_ids) else None
        elif kind_ == "team":
            sport, abbrev = wd.team_ref(val)
            opts[key] = f"{sport}:{abbrev}" if abbrev and sport in SPORTS else ""
    return {"id": str(raw.get("id") or _id())[:12], "kind": kind,
            "x": x, "y": y, "w": w, "h": h, "opts": opts}


def _overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


def clean_face(raw, countdown_ids=None):
    """A face that's safe to store and draw, or None.

    Widgets that overlap one already placed are dropped rather than drawn on
    top of each other: the editor never makes that, so it only ever comes from
    a hand-edited config, and a face with a missing widget is a far better
    outcome than two clocks printed through each other.
    """
    if not isinstance(raw, dict):
        return None
    template = raw.get("template") if raw.get("template") in TEMPLATES else None
    placed = []
    items = raw.get("widgets")
    for item in items if isinstance(items, list) else []:
        try:
            w = clean_widget(item, countdown_ids)
        except (TypeError, ValueError, OverflowError):
            # Hand-edited junk -- an unhashable kind, an infinite x. Dropping
            # the one widget is the same outcome as any other invalid one.
            w = None
        if w is None or any(_overlaps(w, other) for other in placed):
            continue
        placed.append(w)
        if len(placed) >= COLS * ROWS:
            break
    if template and len(placed) != len(TEMPLATES[template][1]):
        # Widgets were added or removed by hand -- it's a custom layout now.
        template = None
    try:
        seconds = raw.get("seconds")
        seconds = None if seconds in (None, "") else max(3, min(600, int(seconds)))
    except (TypeError, ValueError, OverflowError):
        seconds = None
    return {
        "id": str(raw.get("id") or _id())[:12],
        "name": (str(raw.get("name") or "").strip() or "Face")[:28],
        "template": template,
        "color": _hex(raw.get("color"), DEFAULT_COLOR),
        "accent": _hex(raw.get("accent")),
        "highlight": _hex(raw.get("highlight"), DEFAULT_HIGHLIGHT),
        "widgets": placed,
        "active": bool(raw.get("active", True)),
        "seconds": seconds,
    }


def from_template(key: str, name: str | None = None, color: str = DEFAULT_COLOR) -> dict:
    label, slots = TEMPLATES[key]
    return clean_face({
        "name": name or label, "template": key, "color": color,
        "widgets": [{"kind": kind, "x": x, "y": y, "w": w, "h": h}
                    for x, y, w, h, kind in slots],
    })


def apply_template(face: dict, key: str) -> dict:
    """Re-lay `face` out as template `key`, keeping its widgets in order so a
    clock stays a clock when the arrangement changes."""
    _, slots = TEMPLATES[key]
    old = face.get("widgets") or []
    out = []
    for i, (x, y, w, h, kind) in enumerate(slots):
        if i < len(old):
            src = old[i]
            kind, opts = src["kind"], copy.deepcopy(src.get("opts") or {})
        else:
            opts = {}
        mn = wd.WIDGETS[kind]["min"]
        if w < mn[0] or h < mn[1]:
            # Doesn't fit this slot -- fall back to what the template puts there.
            kind, opts = slots[i][4], {}
        out.append({"kind": kind, "x": x, "y": y, "w": w, "h": h, "opts": opts})
    return clean_face({**face, "template": key, "widgets": out})


def defaults() -> list:
    """What a brand-new wall starts with: something good to look at straight
    away, and a second face showing what combining widgets is for."""
    clock = from_template("hero_date", "Clock")
    clock["widgets"][0]["opts"].update({"font": "classic", "weight": "light"})
    today = from_template("agenda", "Today")
    today["widgets"][2]["opts"]["view"] = "now"
    return [clock, today]


# -- v1 lifestyle settings -> faces ---------------------------------------------

_V1_CLOCK = {"segment": "segment", "digital": "digital", "analog": "analog",
             "minimal": "digital"}
_V1_COMPLICATION = {"time": ("clock", {}), "date": ("date", {"style": "line"}),
                    "temp": ("weather", {"view": "now"}),
                    "conditions": ("weather", {"view": "now", "conditions": True}),
                    "hilo": ("weather", {"view": "today", "sun": False}),
                    "message": ("message", {}), "countdown": ("countdown", {})}
_V1_LAYOUT = {
    "solo": [(0, 0, 8, 4)],
    "big_strip": [(0, 0, 8, 3), (0, 3, 8, 1)],
    "halves": [(0, 0, 8, 2), (0, 2, 8, 2)],
    "quad": [(0, 0, 4, 2), (4, 0, 4, 2), (0, 2, 4, 2), (4, 2, 4, 2)],
}


def from_v1(data: dict) -> list:
    """Turn a v1 config's lifestyle screens into faces, so switching to v2
    keeps what was already on the wall.

    Each v1 screen (clock, weather, message, each countdown, each face)
    becomes one face, carrying its colours, styles and toggles across.
    """
    def as_dict(value):
        return value if isinstance(value, dict) else {}

    colors = as_dict(data.get("lifestyle_colors"))
    scale = as_dict(data.get("lifestyle_scale"))
    message = str(data.get("message_text") or "")

    def tint(screen):
        c = as_dict(colors.get(screen))
        return _hex(c.get("main"), DEFAULT_COLOR), _hex(c.get("accent"))

    def size_of(screen):
        try:
            pct = int(scale.get(screen, 100))
        except (TypeError, ValueError, OverflowError):
            pct = 100
        return min(("100", "80", "60", "45"), key=lambda s: abs(int(s) - pct))

    faces = []
    if data.get("clock_enabled"):
        main, accent = tint("clock")
        style = data.get("clock_style") or "segment"
        faces.append({
            "name": "Clock", "color": main, "accent": accent,
            "widgets": [{"kind": "clock", "x": 0, "y": 0, "w": 8, "h": 4, "opts": {
                "style": _V1_CLOCK.get(style, "digital"),
                "seconds": bool(data.get("clock_seconds")),
                "date": bool(data.get("clock_show_date")),
                "dial_time": bool(data.get("clock_analog_digital")),
                "size": "45" if style == "minimal" else size_of("clock"),
            }}],
        })
    if data.get("weather_enabled"):
        main, accent = tint("weather")
        faces.append({
            "name": "Weather", "color": main, "accent": accent,
            "widgets": [{"kind": "weather", "x": 0, "y": 0, "w": 8, "h": 4, "opts": {
                "view": "today",
                "hilo": bool(data.get("weather_show_hilo")),
                "sun": bool(data.get("weather_show_sun", True)),
            }}],
        })
    if data.get("message_enabled") and message.strip():
        main, accent = tint("message")
        faces.append({
            "name": "Message", "color": main, "accent": accent,
            "widgets": [{"kind": "message", "x": 0, "y": 0, "w": 8, "h": 4,
                         "opts": {"text": message}}],
        })
    main, accent = tint("countdown")
    for cd in data.get("countdowns") or []:
        if isinstance(cd, dict) and cd.get("id"):
            faces.append({
                "name": str(cd.get("label") or "Countdown")[:28], "color": main, "accent": accent,
                "widgets": [{"kind": "countdown", "x": 0, "y": 0, "w": 8, "h": 4,
                             "opts": {"countdown_id": cd["id"]}}],
            })
    for f in data.get("faces") or []:
        if not isinstance(f, dict) or not isinstance(f.get("layout"), str) \
                or f["layout"] not in _V1_LAYOUT:
            continue
        boxes = _V1_LAYOUT[f["layout"]]
        slots = f.get("slots") or []
        placed = []
        for i, (x, y, w, h) in enumerate(boxes):
            slot = slots[i] if i < len(slots) and isinstance(slots[i], dict) else {}
            ref = slot.get("kind")
            kind, opts = (_V1_COMPLICATION.get(ref, (None, None)) if isinstance(ref, str)
                          else (None, None))
            if kind is None:
                continue
            opts = dict(opts)
            if kind == "message":
                opts["text"] = message
            if kind == "countdown":
                opts["countdown_id"] = slot.get("countdown_id")
            placed.append({"kind": kind, "x": x, "y": y, "w": w, "h": h, "opts": opts})
        if placed:
            faces.append({"name": f.get("name") or "Face", "widgets": placed,
                          "active": bool(f.get("active", True))})

    ids = {c.get("id") for c in data.get("countdowns") or []
           if isinstance(c, dict) and isinstance(c.get("id"), str)}
    return [face for face in (clean_face(f, ids) for f in faces) if face]


def template_list() -> list:
    return [{"key": k, "label": label,
             "slots": [{"x": x, "y": y, "w": w, "h": h, "kind": kind}
                       for x, y, w, h, kind in slots]}
            for k, (label, slots) in TEMPLATES.items()]
