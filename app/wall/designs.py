"""Clock designs: finished, full-panel clocks, each drawn as one picture.

The wall used to be built from widgets on a grid. That's flexible, but most
of what it could make looked assembled rather than designed, and getting a
good one meant knowing which of a few dozen switches to flip. A design is the
other way round: every pixel of the layout is decided here, and the only
things left to the owner are the ones that can't make it look worse -- the
colour, 12 or 24 hour, and seconds where the design has a place for them.

Each design draws into the full 128 x 64 panel. They share one rule: one
thing big, everything else small and quiet. The time is the face; a date or
the temperature sits under or beside it in the secondary colour, never
competing with it.
"""

import math

from . import icons
from . import type as tp
from . import widgets as wd

W, H = 128, 64


# -- shared pieces ---------------------------------------------------------------

def _hm(now, o):
    return wd._hour(now, o), f"{now.minute:02d}"


def _ampm(now, o):
    return None if o.get("hour24") else ("AM" if now.hour < 12 else "PM")


def _time_row(p, box, now, o, color, side_color, fam, wt, side_scale=0.30):
    """The time as large as fits `box`, AM/PM (and seconds) in a small column
    to its right. Sized off the widest digits, so it never jumps about."""
    hh, mm = _hm(now, o)
    t = f"{hh}:{mm}"
    ref = tp.widest_digits(t, fam, wt)
    side = []
    if _ampm(now, o):
        side.append(("top", _ampm(now, o)))
    if o.get("seconds"):
        side.append(("bottom", f"{now.second:02d}"))
    x, y, w, h = box
    size = tp.fit(ref, fam, wt, w, h)
    while True:
        tw, _ = tp.ink_size(ref, fam, wt, size)
        _, th = tp.ink_size(ref, fam, wt, size)
        ss = max(7, min(14, round(th * side_scale)))
        sw = (max(tp.ink_size(s, tp.LABEL_FAMILY, "bold", ss)[0] for _, s in side)
              + max(2, ss // 3)) if side else 0
        if tw + sw <= w or size <= 8:
            break
        size -= 1
    mw, _ = tp.ink_size(t, fam, wt, size)
    # Centre the group as it will look at its widest, then draw the real
    # digits from the same left edge -- so the colon never wanders.
    left = round(x + (w - (tw + sw)) / 2) + (tw - mw) // 2
    top = round(y + (h - th) / 2)
    p.text(t, left, top, color, size, fam, wt, anchor="lt")
    sx = left + mw + max(2, ss // 3)
    for where, s in side:
        if where == "top":
            p.text(s, sx, top, side_color, ss, tp.LABEL_FAMILY, "bold", anchor="lt")
        else:
            p.text(s, sx, top + th, side_color, ss, tp.LABEL_FAMILY, "bold", anchor="lb")
    return top, th


def _date_text(p, now, box, color, weight="regular", forms=None, hi=11):
    """The longest form of today's date that fits `box` at a readable size."""
    forms = forms or [now.strftime("%A, %B %-d"), now.strftime("%A, %b %-d"),
                      now.strftime("%a, %b %-d"), now.strftime("%b %-d")]
    want = min(box[3], hi)
    for text in forms:
        size = p.fit_size(text, box, weight=weight, hi=want)
        if size >= min(want, 9) or text == forms[-1]:
            p.text_box(text, box, color, weight=weight, size=size)
            return


def _weather_bits(ctx):
    wx = ctx.weather
    if not wx:
        return None
    kind = wx.get("kind") or {"clear": "clear", "rain": "rain", "snow": "snow"}.get(
        wx.get("icon"), "cloud")
    temp = wx.get("temp")
    return kind, f"{'--' if temp is None else temp}°"


# -- the designs ----------------------------------------------------------------

def classic(p, o, ctx):
    """Light, wide numerals with the date underneath. The default: it reads
    as a clock from anywhere in a room and looks at home in any of them."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    _time_row(p, (4, 3, 120, 41), now, o, main, accent, "classic", "light")
    _date_text(p, now, (6, 50, 116, 11), accent)


def bold(p, o, ctx):
    """The time and nothing else, as big and heavy as the panel allows."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    _time_row(p, (3, 6, 122, 52), now, o, main, accent, "classic", "bold", side_scale=0.26)


def split(p, o, ctx):
    """Tall numerals on the left, a calendar leaf on the right -- the
    shape of a desk clock."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    hh, mm = _hm(now, o)
    t = f"{hh}:{mm}"
    fam, wt = "tall", "regular"
    ref = tp.widest_digits("00:00", fam, wt)
    size = tp.fit(ref, fam, wt, 82, 54)
    tw, th = tp.ink_size(ref, fam, wt, size)
    mw, _ = tp.ink_size(t, fam, wt, size)
    top = round((H - th) / 2)
    p.text(t, 4 + (tw - mw), top, main, size, fam, wt, anchor="lt")
    # Hairline divider, then weekday / day / month.
    div_x = 4 + tw + 5
    p.rect((div_x, 10, 1, 44), tp.tint(accent, 0.55))
    col = (div_x + 2, 0, W - div_x - 3, H)
    cx = col[0] + col[2] // 2
    p.text(now.strftime("%a").upper(), cx, 9, accent, 10, weight="bold", anchor="mt")
    day = str(now.day)
    ds = p.fit_size(tp.widest_digits(day.rjust(2, "0")), (0, 0, col[2] - 4, 26), hi=30)
    p.text(day, cx, 32, main, ds, weight="regular", anchor="mm")
    p.text(now.strftime("%b").upper(), cx, 55, accent, 10, weight="bold", anchor="mb")
    if o.get("seconds"):
        # A slim bar under the numerals filling over the minute.
        frac = now.second / 59
        p.rect((4, H - 4, tw, 1), tp.tint(accent, 0.25))
        p.rect((4, H - 4, max(1, round(tw * frac)), 1), ctx.highlight)


def serif(p, o, ctx):
    """A display serif with a hairline and the date set small below --
    the most 'framed print' of the set."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    _time_row(p, (6, 4, 116, 36), now, o, main, accent, "serif", "regular",
              side_scale=0.28)
    line_y = 46
    p.rect((W // 2 - 14, line_y, 28, 1), tp.tint(accent, 0.7))
    forms = [now.strftime("%A  %B %-d").upper(), now.strftime("%A  %b %-d").upper(),
             now.strftime("%a  %b %-d").upper()]
    _date_text(p, now, (4, 51, 120, 9), accent, weight="bold", forms=forms, hi=9)


def _dial(p, box, now, o, ctx, main, accent):
    """Twelve markers -- bars at the quarters, single dots between -- and
    tapered hands. On an LED a minor tick drawn as a short anti-aliased line
    is a smudge; a dot is crisp."""
    x, y, n, _ = box
    cx, cy, r = x + n / 2 - 0.5, y + n / 2 - 0.5, n / 2 - 1
    for i in range(12):
        a = math.radians(i * 30 - 90)
        if i % 3:
            px, py = round(cx + (r - 1) * math.cos(a)), round(cy + (r - 1) * math.sin(a))
            p.rect((px, py, 1, 1), tp.tint(accent, 0.9))

    def bar(d, s, a, r0, r1, width):
        d.line(((cx - x + r0 * math.cos(a)) * s, (cy - y + r0 * math.sin(a)) * s,
                (cx - x + r1 * math.cos(a)) * s, (cy - y + r1 * math.sin(a)) * s),
               fill=255, width=max(s, round(width * s)))

    p.shape(main, (x, y, n, n), lambda d, s: [bar(d, s, math.radians(i * 90 - 90), r * 0.80, r, 2.2)
                                               for i in range(4)])

    def hand(angle, length, width, tail=0.0):
        def fn(d, s):
            ox, oy = (cx - x) * s, (cy - y) * s
            ex, ey = ox + length * s * math.cos(angle), oy + length * s * math.sin(angle)
            bx, by = ox - tail * s * math.cos(angle), oy - tail * s * math.sin(angle)
            ws = max(s, round(width * s))
            d.line((bx, by, ex, ey), fill=255, width=ws)
            rr = ws / 2
            d.ellipse((ex - rr, ey - rr, ex + rr, ey + rr), fill=255)
            d.ellipse((bx - rr, by - rr, bx + rr, by + rr), fill=255)
        return fn

    h_ang = math.radians((now.hour % 12 + now.minute / 60) / 12 * 360 - 90)
    m_ang = math.radians((now.minute + now.second / 60) / 60 * 360 - 90)
    p.shape(main, (x, y, n, n), hand(h_ang, r * 0.50, 3.4))
    p.shape(main, (x, y, n, n), hand(m_ang, r * 0.78, 2.4))
    if o.get("seconds"):
        s_ang = math.radians(now.second * 6 - 90)
        p.shape(ctx.highlight, (x, y, n, n), hand(s_ang, r * 0.84, 1.0, tail=r * 0.16))
    p.dot(round(cx), round(cy), 2, ctx.highlight if o.get("seconds") else main)


def analog(p, o, ctx):
    """A clean dial, with the day and date beside it -- or, with digital
    time on, the time in numbers beside it and the date underneath. (On the
    dial itself the hands cover the numbers half the day.)"""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    n = 60
    _dial(p, (4, 2, n, n), now, o, ctx, main, accent)
    col = (n + 10, 0, W - n - 14, H)
    cx = col[0] + col[2] // 2
    if o.get("dial_time"):
        hh, mm = _hm(now, o)
        t = f"{hh}:{mm}"
        ref = tp.widest_digits("00:00")   # same size all day, one-digit hours too
        size = p.fit_size(ref, (0, 0, col[2], 22), weight="regular", hi=24)
        p.text(t, cx, 26, main, size, weight="regular", anchor="mm")
        ampm = _ampm(now, o)
        p.text(f"{ampm}" if ampm else now.strftime("%a").upper(), cx, 41, accent, 8,
               weight="bold", anchor="mm")
        p.text(now.strftime("%b %-d") if ampm else now.strftime("%b %-d").upper(), cx, 52,
               accent, 9, weight="regular" if ampm else "bold", anchor="mm")
        return
    day_name = now.strftime("%A")
    if p.fit_size(day_name, (0, 0, col[2], 10), weight="bold", hi=10) < 10:
        day_name = now.strftime("%a")
    p.text(day_name, cx, 12, accent, 10, weight="bold", anchor="mt")
    day = str(now.day)
    ds = p.fit_size(tp.widest_digits(day.rjust(2, "0")), (0, 0, col[2], 24), hi=26)
    p.text(day, cx, 34, main, ds, weight="light", anchor="mm")
    month = now.strftime("%B")
    if p.fit_size(month, (0, 0, col[2], 10), hi=10) < 10:
        month = now.strftime("%b")
    p.text(month, cx, 52, accent, 10, weight="regular", anchor="mb")


def weather(p, o, ctx):
    """The time with today's weather and date along the bottom -- the one
    to pick if the wall is the first thing you look at in the morning."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    _time_row(p, (4, 2, 120, 38), now, o, main, accent, "classic", "regular")
    p.rect((6, 45, 116, 1), tp.tint(accent, 0.3))
    bits = _weather_bits(ctx)
    date = now.strftime("%a %b %-d")
    if bits:
        kind, temp = bits
        icons.draw(p, kind, (6, 48, 14, 14))
        p.text(temp, 23, 55, main, 11, weight="bold", anchor="lm")
        p.text(date, 122, 55, accent, 11, weight="regular", anchor="rm")
    else:
        _date_text(p, now, (6, 49, 116, 12), accent)


def retro(p, o, ctx):
    """Seven-segment digits, like an old bedside clock."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    wd._clock_segment(p, (6, 6, 116, 38), o, ctx, now, main, accent)
    p.text_box(now.strftime("%a %b %-d").upper(), (6, 51, 116, 9), accent, weight="bold", hi=8)


def minimal(p, o, ctx):
    """Small and quiet, mostly dark -- for a bedroom, or a wall that
    shouldn't be the brightest thing in the room."""
    now, main, accent = ctx.now, ctx.main, ctx.accent
    hh, mm = _hm(now, o)
    t = f"{hh}:{mm}"
    fam, wt = "classic", "light"
    size = 24
    ref = tp.widest_digits(t, fam, wt)
    tw, th = tp.ink_size(ref, fam, wt, size)
    mw, _ = tp.ink_size(t, fam, wt, size)
    top = 18
    p.text(t, (W - tw) // 2 + (tw - mw) // 2, top, main, size, fam, wt, anchor="lt")
    sub = now.strftime("%a %-d").upper()
    if _ampm(now, o):
        sub = f"{_ampm(now, o)}  ·  {sub}"
    p.text(sub, W // 2, top + th + 7, tp.tint(accent, 0.85), 8, weight="bold", anchor="mt")
    if o.get("seconds"):
        # One dot circling the time, a second per step.
        a = math.radians(now.second * 6 - 90)
        p.dot(round(W / 2 + 52 * math.cos(a)), round(32 + 28 * math.sin(a)), 1, ctx.highlight)


# key: (label, draw, has seconds)
DESIGNS = {
    "classic": ("Classic", classic, True),
    "bold": ("Bold", bold, True),
    "split": ("Desk", split, True),
    "serif": ("Serif", serif, False),
    "analog": ("Analog", analog, True),
    "weather": ("Weather", weather, False),
    "retro": ("Retro", retro, True),
    "minimal": ("Minimal", minimal, True),
}
DEFAULT = "classic"


def draw(p, box, o, ctx):
    """The widget entry point: designs always take the whole panel."""
    key = o.get("design") if o.get("design") in DESIGNS else DEFAULT
    _, fn, has_seconds = DESIGNS[key]
    fn(p, {**o, "seconds": bool(o.get("seconds")) and has_seconds}, ctx)


def catalog() -> list:
    return [{"key": k, "label": v[0], "seconds": v[2]} for k, v in DESIGNS.items()]
