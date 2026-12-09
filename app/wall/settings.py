"""The wall's settings, and the screens they turn into.

The owner makes a handful of choices -- a clock design, a colour, 12 or 24
hour, seconds, and which extra screens take turns with the clock. Everything
else is decided by the designs. Those choices are stored here; the faces the
renderer and the rotation work with are BUILT from them, so there's no
second copy to drift out of step.
"""

from ..config import SPORTS
from . import designs
from . import faces as fc
from . import widgets as wd

EXTRAS = ("weather", "calendar", "countdowns", "message", "team")
EXTRA_LABELS = {"weather": "Weather", "calendar": "Calendar", "countdowns": "Countdowns",
                "message": "Message", "team": "Team score"}

PALETTE = [
    ("White", "#FFFFFF"), ("Warm", "#FFE2B8"), ("Amber", "#FFB020"),
    ("Coral", "#FF6A4D"), ("Rose", "#FF7EB6"), ("Lilac", "#B79CFF"),
    ("Ice", "#8FD6FF"), ("Mint", "#5EF2B0"),
]


def default() -> dict:
    return {"design": designs.DEFAULT, "color": "#FFFFFF", "hour24": False, "seconds": False,
            "dial_time": False,
            "show": {k: False for k in EXTRAS}, "message": "", "team": ""}


def clean(raw, base=None) -> dict:
    """`raw` laid over `base` (or the defaults), keeping only valid values --
    so a patch of one field is a whole valid settings block afterwards."""
    out = default() if base is None else {**base, "show": dict(base["show"])}
    if not isinstance(raw, dict):
        return out
    if raw.get("design") in designs.DESIGNS:
        out["design"] = raw["design"]
    color = wd.parse_color(raw.get("color"))
    if color:
        out["color"] = "#{:02X}{:02X}{:02X}".format(*color)
    for key in ("hour24", "seconds", "dial_time"):
        if key in raw:
            out[key] = bool(raw[key])
    show = raw.get("show")
    if isinstance(show, dict):
        for k in EXTRAS:
            if k in show:
                out["show"][k] = bool(show[k])
    if "message" in raw:
        out["message"] = str(raw.get("message") or "")[:200]
    if "team" in raw:
        sport, abbrev = wd.team_ref(raw.get("team"))
        out["team"] = f"{sport}:{abbrev}" if abbrev and sport in SPORTS else ""
    return out


def _face(fid, name, color, kind, opts):
    return fc.clean_face({
        "id": fid, "name": name, "color": color,
        "widgets": [{"id": fid, "kind": kind, "x": 0, "y": 0, "w": fc.COLS, "h": fc.ROWS, "opts": opts}],
    })


FIXED_IDS = ("clock", "weather", "calendar", "message", "team")


def is_built(face_id: str) -> bool:
    """Whether a face id is one build() makes, rather than one the owner made."""
    return face_id in FIXED_IDS or str(face_id).startswith("cd-")


def build(s: dict, countdowns: list, custom: list | None = None) -> list:
    """The faces the wall cycles through: the clock, the extras that are on,
    then the owner's own faces. Ids are fixed per built screen so 'show this
    one now' and the Now tab keep pointing at the right thing as settings
    change."""
    color = s["color"]
    label = designs.DESIGNS[s["design"]][0]
    faces = [_face("clock", f"Clock · {label}", color, "design",
                   {"design": s["design"], "hour24": s["hour24"], "seconds": s["seconds"],
                    "dial_time": s["dial_time"]})]
    show = s["show"]
    if show["weather"]:
        faces.append(_face("weather", "Weather", color, "weather", {"view": "today"}))
    if show["calendar"]:
        faces.append(_face("calendar", "Calendar", color, "calendar", {}))
    if show["countdowns"]:
        for cd in countdowns:
            faces.append(_face("cd-" + cd["id"], cd.get("label") or "Countdown", color,
                               "countdown", {"countdown_id": cd["id"]}))
    if show["message"] and s["message"].strip():
        faces.append(_face("message", "Message", color, "message", {"text": s["message"]}))
    if show["team"] and s["team"]:
        faces.append(_face("team", "Team score", color, "team", {"team": s["team"]}))
    ids = {c["id"] for c in countdowns}
    out = []
    for f in faces:
        for w in f["widgets"]:
            if w["kind"] == "countdown" and w["opts"].get("countdown_id") not in ids:
                break
        else:
            out.append(f)
    # The owner's faces keep their own on/off; the rotation skips the off ones.
    return out + [f for f in custom or [] if not is_built(f["id"])]


def from_faces(old: list) -> dict:
    """Settings that keep what a pre-design wall was showing, as near as the
    simpler model allows: its colour and clock format, and an extra screen
    for each kind of widget it had on an active face."""
    s = default()
    active = [f for f in old or [] if isinstance(f, dict) and f.get("active", True)]
    if active:
        s = clean({"color": active[0].get("color")}, s)
    for f in active:
        for w in f.get("widgets") or []:
            kind, o = w.get("kind"), w.get("opts") or {}
            if kind == "clock":
                s["hour24"] = s["hour24"] or bool(o.get("hour24"))
                style = o.get("style")
                if style == "analog":
                    s["design"] = "analog"
                elif style == "segment":
                    s["design"] = "retro"
            elif kind == "weather":
                s["show"]["weather"] = True
            elif kind == "calendar":
                s["show"]["calendar"] = True
            elif kind == "countdown":
                s["show"]["countdowns"] = True
            elif kind == "message" and str(o.get("text") or "").strip():
                s["show"]["message"] = True
                s["message"] = s["message"] or str(o["text"])[:200]
            elif kind == "team" and o.get("team"):
                s["show"]["team"] = True
                s["team"] = s["team"] or clean({"team": o["team"]})["team"]
    return s


def catalog() -> dict:
    return {"designs": designs.catalog(),
            "palette": [{"name": n, "hex": h} for n, h in PALETTE],
            "extras": [{"key": k, "label": EXTRA_LABELS[k]} for k in EXTRAS]}
