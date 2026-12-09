"""The pieces a wall face is built from.

Every widget draws itself into whatever box it's given and adapts to the
shape: a clock in a strip is one line, the same clock filling the panel grows
an AM/PM column and the date. That's what lets one face be rearranged freely
without any widget ever looking squeezed.

Each widget also DESCRIBES its options (OPTIONS below) -- the control center
builds its settings sheet from that description, so adding an option here is
the whole job; nothing in the page has to change to show it.
"""

import datetime
import math

from ..render import logos
from ..render.lifestyle_countdown import remaining_seconds
from . import icons
from . import type as tp

GREY = (128, 132, 140)


# -- geometry ------------------------------------------------------------------

def inset(box, dx, dy=None):
    dy = dx if dy is None else dy
    x, y, w, h = box
    return (x + dx, y + dy, max(0, w - 2 * dx), max(0, h - 2 * dy))


def pad(box):
    """Breathing room inside a widget's cells. Widgets set edge to edge read
    as one cramped block; a few pixels each is what makes a face look laid
    out rather than packed."""
    _, _, w, h = box
    return inset(box, 3 if min(w, h) >= 32 else 2)


def split_v(box, weights, gap=1):
    """Stack rows sized by weight; the last row takes the remainder."""
    x, y, w, h = box
    live = [wt for wt in weights if wt > 0]
    spare = h - gap * (len(live) - 1)
    total = sum(live) or 1
    out, top = [], y
    for i, wt in enumerate(weights):
        if wt <= 0:
            out.append(None)
            continue
        last = i == len(weights) - 1 or all(v <= 0 for v in weights[i + 1:])
        rh = (y + h - top) if last else round(spare * wt / total)
        out.append((x, top, w, rh))
        top += rh + gap
    return out


def split_h(box, weights, gap=1):
    x, y, w, h = box
    rows = split_v((y, x, h, w), weights, gap)
    return [None if r is None else (r[1], r[0], r[3], r[2]) for r in rows]


# -- colour --------------------------------------------------------------------

def parse_color(value, fallback=None):
    try:
        text = str(value).strip().lstrip("#")
        # Hex digits only: int("-F", 16) is -15, and a negative channel
        # raises in the matrix library when the face is drawn.
        if len(text) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in text):
            return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except (TypeError, ValueError):
        pass
    return fallback


def colors(o, ctx):
    """(main, accent) for one widget: its own colour if it has one, else the
    face's. A widget-level colour brings its own quieter accent with it, so a
    red clock on a white face doesn't end up with white-grey seconds."""
    own = parse_color(o.get("color"))
    if own:
        return own, tp.tint(own, 0.62)
    return ctx.main, ctx.accent


# -- the options vocabulary ----------------------------------------------------
# Rendered by the control center as segmented controls, switches and pickers.
# `when` hides an option unless another one has a given value.

def choice(key, label, choices, default, when=None):
    return {"key": key, "label": label, "type": "choice", "default": default,
            "choices": [{"key": k, "label": v} for k, v in choices], "when": when}


def toggle(key, label, default=False, when=None):
    return {"key": key, "label": label, "type": "bool", "default": default, "when": when}


COLOR_OPT = {"key": "color", "label": "Colour", "type": "color", "default": None, "when": None}
FAMILY_CHOICES = [(k, tp.FAMILIES[k]["label"]) for k in tp.FAMILY_KEYS]
WEIGHT_CHOICES = [("light", "Light"), ("regular", "Regular"), ("bold", "Bold")]
SIZE_CHOICES = [("100", "Full"), ("80", "Large"), ("60", "Medium"), ("45", "Small")]


def _scaled(box, o):
    """The v1 'size on the panel' slider, as a choice: shrink the box, keep
    the centre."""
    try:
        pct = max(30, min(100, int(o.get("size") or 100)))
    except (TypeError, ValueError):
        pct = 100
    if pct >= 100:
        return box
    x, y, w, h = box
    nw, nh = round(w * pct / 100), round(h * pct / 100)
    return x + (w - nw) // 2, y + (h - nh) // 2, nw, nh


# =============================================================================
# Clock
# =============================================================================

def _hour(now, o):
    return now.strftime("%H") if o.get("hour24") else str(int(now.strftime("%I")))


def _date_line(p, now, box, color):
    """The longest form of today's date that still reads at this height."""
    h = box[3]
    forms = [now.strftime("%A, %B %-d"), now.strftime("%A, %b %-d"),
             now.strftime("%a, %b %-d"), now.strftime("%b %-d")]
    want = min(h, 13)
    for text in forms:
        size = p.fit_size(text, box, hi=want)
        if size >= min(want, 9) or text == forms[-1]:
            p.text_box(text, box, color, size=size)
            return


def _clock_stacked(p, box, o, now, main, accent, fam, wt):
    """Hours over minutes, for a box closer to square than to a strip.

    "10:42" on one line in a 64 x 64 square is a 16px clock with a band of
    nothing above and below it. Stacked, the same square holds two 26px
    rows -- the Numerals face, more or less.
    """
    x, y, w, h = box
    hh, mm = _hour(now, o), f"{now.minute:02d}"
    top_row, bottom_row = split_v(box, [1, 1], gap=max(2, h // 14))
    wide = tp.widest_digits("00", fam, wt)
    size = min(tp.fit(wide, fam, wt, w, top_row[3]), tp.fit(wide, fam, wt, w, bottom_row[3]))
    p.text_box(hh, top_row, main, fam, wt, size=size)
    p.text_box(mm, bottom_row, main, fam, wt, size=size)
    if o.get("seconds"):
        p.text(f"{now.second:02d}", x + w, y + h, accent, max(7, h // 8), anchor="rb")


def _clock_digital(p, box, o, ctx, now, main, accent):
    fam = o.get("font") or "classic"
    wt = o.get("weight") or "regular"
    t = f"{_hour(now, o)}:{now.minute:02d}"
    ref = tp.widest_digits(t, fam, wt)

    x, y, w, h = box
    if h >= 40 and w < h * 1.35:
        _clock_stacked(p, box, o, now, main, accent, fam, wt)
        return
    side = []
    if not o.get("hour24") and o.get("ampm", True):
        side.append(("top", "AM" if now.hour < 12 else "PM"))
    if o.get("seconds"):
        side.append(("bottom", f"{now.second:02d}"))

    # The side column is sized off the time's height, which depends on how
    # wide the column is -- one pass with an estimate settles it.
    side_size = max(7, min(16, round(h * 0.26)))
    side_w = 0
    if side:
        side_w = max(tp.ink_size(s, tp.LABEL_FAMILY, "bold", side_size)[0]
                     for _, s in side) + max(2, side_size // 4)
        if side_w > w * 0.3:
            side, side_w = [], 0

    size = tp.fit(ref, fam, wt, w - side_w, h)
    while True:
        mw, _ = tp.ink_size(t, fam, wt, size)
        _, rh = tp.ink_size(ref, fam, wt, size)
        if side:
            side_size = max(7, min(16, round(rh * 0.30)))
            side_w = max(tp.ink_size(sv, tp.LABEL_FAMILY, "bold", side_size)[0]
                         for _, sv in side) + max(2, side_size // 4)
        # Measured once more as actually laid out: the side column is sized
        # off the final digits, so check the whole row really fits.
        if mw + side_w <= w or size <= 8:
            break
        size -= 1
    left = round(x + (w - (mw + side_w)) / 2)
    top = round(y + (h - rh) / 2)
    p.text(t, left, top, main, size, fam, wt, anchor="lt")
    sx = left + mw + max(2, side_size // 4)
    for where, s in side:
        if where == "top":
            p.text(s, sx, top, accent, side_size, tp.LABEL_FAMILY, "bold", anchor="lt")
        else:
            p.text(s, sx, top + rh, accent, side_size, tp.LABEL_FAMILY, "bold", anchor="lb")


def _clock_analog(p, box, o, ctx, now, main, accent):
    x, y, w, h = box
    n = min(w, h)
    # With room to spare beside the dial, the date sits there, the way a
    # watch carries a complication -- otherwise the dial gets the whole box.
    date_box = None
    if o.get("date") and w - n >= 34:
        dial_x = x + (w - n - min(w - n, n)) // 2
        date_box = (dial_x + n + 2, y, min(w - n, n) - 2, h)
    else:
        dial_x = x + (w - n) // 2
    r = n / 2 - 0.5
    cx, cy = dial_x + n / 2, y + (h - n) / 2 + n / 2
    region = (dial_x, y + (h - n) // 2, n, n)
    rx, ry = region[0], region[1]

    def ticks(major):
        def fn(d, s):
            for i in range(12):
                if (i % 3 == 0) != major:
                    continue
                a = math.radians(i * 30 - 90)
                r0 = r * (0.78 if major else 0.86)
                width = max(s, round(n * (0.05 if major else 0.03) * s))
                d.line(((cx - rx + r0 * math.cos(a)) * s, (cy - ry + r0 * math.sin(a)) * s,
                        (cx - rx + r * 0.98 * math.cos(a)) * s, (cy - ry + r * 0.98 * math.sin(a)) * s),
                       fill=255, width=width)
        return fn
    p.shape(accent, region, ticks(False))
    p.shape(main, region, ticks(True))

    if o.get("dial_time"):
        win_w, win_h = round(n * 0.52), max(8, round(n * 0.2))
        wb = (round(cx - win_w / 2), round(cy + r * 0.32), win_w, win_h)
        p.text_box(f"{_hour(now, o)}:{now.minute:02d}", wb, accent, weight="bold")

    def hand(angle, length, width, tail=0.0):
        def fn(d, s):
            ox, oy = (cx - rx) * s, (cy - ry) * s
            ex, ey = ox + length * s * math.cos(angle), oy + length * s * math.sin(angle)
            bx, by = ox - tail * s * math.cos(angle), oy - tail * s * math.sin(angle)
            ws = max(s, round(width * s))
            d.line((bx, by, ex, ey), fill=255, width=ws)
            rr = ws / 2
            d.ellipse((ex - rr, ey - rr, ex + rr, ey + rr), fill=255)
        return fn

    h_ang = math.radians((now.hour % 12 + now.minute / 60) / 12 * 360 - 90)
    m_ang = math.radians((now.minute + now.second / 60) / 60 * 360 - 90)
    p.shape(main, region, hand(h_ang, r * 0.52, max(1.6, n * 0.075)))
    p.shape(main, region, hand(m_ang, r * 0.80, max(1.2, n * 0.05)))
    if o.get("seconds"):
        s_ang = math.radians(now.second / 60 * 360 - 90)
        p.shape(ctx.highlight, region, hand(s_ang, r * 0.86, 1.0, tail=r * 0.18))
    p.dot(round(cx), round(cy), max(1, round(n * 0.035)),
          ctx.highlight if o.get("seconds") else main)

    if date_box:
        _date_stack(p, date_box, now, main, accent)


SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgecd", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}


def _segment_metrics(groups, w, h):
    """(dh, dw, gap, colon_w, total) for the tallest digits that fit, or None."""
    digits = sum(len(g) for g in groups)
    colons = len(groups) - 1
    for dh in range(h, 6, -1):
        dw = max(4, round(dh * 0.56))
        gap = max(1, round(dw * 0.22))
        colon_w = max(2, round(dw * 0.30))
        total = digits * dw + (digits - 1) * gap + colons * (colon_w + gap)
        if total <= w:
            return dh, dw, gap, colon_w, total
    return None


def _clock_segment(p, box, o, ctx, now, main, accent):
    x, y, w, h = box
    groups = [_hour(now, o), f"{now.minute:02d}"]
    if o.get("seconds"):
        groups.append(f"{now.second:02d}")
    fit = _segment_metrics(groups, w, h)
    if fit is None and len(groups) == 3:
        # No room for seconds at a size that reads: drop them before
        # dropping the style.
        groups = groups[:2]
        fit = _segment_metrics(groups, w, h)
    if fit is None:
        _clock_digital(p, box, {**o, "seconds": False}, ctx, now, main, accent)
        return
    dh, dw, gap, colon_w, total = fit
    colons = len(groups) - 1
    t = max(1, round(dh / 8))
    left, top = x + (w - total) // 2, y + (h - dh) // 2
    half = dh // 2
    for gi, grp in enumerate(groups):
        for ch in grp:
            segs = SEGMENTS[ch]
            bars = {
                "a": (left + t, top, dw - 2 * t, t),
                "g": (left + t, top + half - t // 2, dw - 2 * t, t),
                "d": (left + t, top + dh - t, dw - 2 * t, t),
                "f": (left, top + t // 2, t, half - t // 2),
                "b": (left + dw - t, top + t // 2, t, half - t // 2),
                "e": (left, top + half, t, half - t // 2),
                "c": (left + dw - t, top + half, t, half - t // 2),
            }
            for seg, bar in bars.items():
                # Unlit segments ghost faintly, the way a real segment display
                # never goes fully dark.
                p.rect(bar, main if seg in segs else tp.tint(main, 0.07))
            left += dw + gap
        if gi < colons:
            dot = max(1, t)
            cxx = left + colon_w // 2 - dot // 2
            p.rect((cxx, top + dh // 3 - dot // 2, dot, dot), main)
            p.rect((cxx, top + dh * 2 // 3 - dot // 2, dot, dot), main)
            left += colon_w + gap


def draw_clock(p, box, o, ctx):
    now = ctx.now
    main, accent = colors(o, ctx)
    box = _scaled(pad(box), o)
    style = o.get("style") or "digital"
    if o.get("date") and style != "analog" and box[3] >= 26:
        time_box, date_box = split_v(box, [3, 1], gap=2)
        _date_line(p, now, date_box, accent)
        box = time_box
    if style == "analog":
        _clock_analog(p, box, o, ctx, now, main, accent)
    elif style == "segment":
        _clock_segment(p, box, o, ctx, now, main, accent)
    else:
        _clock_digital(p, box, o, ctx, now, main, accent)


# =============================================================================
# Date
# =============================================================================

def _date_stack(p, box, now, main, accent):
    """Weekday over a big day number, month underneath when there's room --
    the calendar-leaf shape."""
    h = box[3]
    show_month = h >= 40
    rows = split_v(box, [1.0, 3.0, 1.0 if show_month else 0], gap=1)
    full = now.strftime("%A")
    fits = p.fit_size(full, rows[0], weight="bold", hi=13) >= min(rows[0][3], 9)
    p.text_box(full if fits else now.strftime("%a"), rows[0], accent, weight="bold", hi=13)
    p.text_box(str(now.day), rows[1], main, weight="regular",
               sample=tp.widest_digits(str(now.day).rjust(2, "0")))
    if show_month:
        p.text_box(now.strftime("%B"), rows[2], accent, weight="regular", hi=12)


def draw_date(p, box, o, ctx):
    main, accent = colors(o, ctx)
    box = pad(box)
    style = o.get("style") or "auto"
    _, _, w, h = box
    if style == "stack" or (style == "auto" and h >= 28 and w <= h * 2.4):
        _date_stack(p, box, ctx.now, main, accent)
    else:
        _date_line(p, ctx.now, box, main)


# =============================================================================
# Calendar
# =============================================================================

def _month_days(now, monday_first):
    first = now.replace(day=1)
    offset = (first.weekday() + (0 if monday_first else 1)) % 7
    nxt = (first.replace(year=first.year + 1, month=1) if first.month == 12
           else first.replace(month=first.month + 1))
    days = (nxt - first).days
    cells = [None] * offset + list(range(1, days + 1))
    while len(cells) % 7:
        cells.append(None)
    return [cells[i:i + 7] for i in range(0, len(cells), 7)]


def _day_cell(p, cx, top, day, today, past, main, accent, cell_w, font="4x6"):
    label = str(day)
    if day == today:
        pill_w = min(cell_w, 4 * len(label) + 3)
        p.rect((round(cx - pill_w / 2), top - 1, pill_w, 8 if font == "4x6" else 9), main)
        p.pixel_text(label, round(cx), top, (0, 0, 0), font, anchor="mt")
    else:
        p.pixel_text(label, round(cx), top, tp.tint(accent, 0.6) if past else main, font,
                     anchor="mt")


def draw_calendar(p, box, o, ctx):
    main, accent = colors(o, ctx)
    now = ctx.now
    monday = o.get("week_start") == "monday"
    x, y, w, h = pad(box)
    letters = "MTWTFSS" if monday else "SMTWTFS"

    if h < 40:
        # A strip has no height to spare for padding: letter over date needs
        # all fourteen pixels a one-row widget has inside its edge.
        x, y, w, h = inset(box, 2, 1)
        # A week strip: the seven days around today, today lit.
        start = now - datetime.timedelta(days=(now.weekday() + (0 if monday else 1)) % 7)
        col = w / 7
        big = h >= 14 and col >= 12
        font = "5x7" if big else "4x6"
        for i in range(7):
            d = start + datetime.timedelta(days=i)
            cx = x + col * i + col / 2
            p.pixel_text(letters[i], round(cx), y, tp.tint(accent, 0.8), "4x6", anchor="mt")
            _day_cell(p, cx, y + h - (7 if big else 6), d.day,
                      now.day if d.month == now.month and d.day == now.day else None,
                      d.date() < now.date(), main, accent, col, font)
        return

    weeks = _month_days(now, monday)
    header_h = 10
    show_letters = h >= header_h + 8 + len(weeks) * 8
    month = now.strftime("%B")
    size = p.fit_size(month, (x, y, w, header_h), weight="bold", hi=10)
    mw = tp.ink_size(month, tp.LABEL_FAMILY, "bold", size)[0]
    yw = tp.ink_size(str(now.year), tp.LABEL_FAMILY, "medium", size)[0]
    with_year = mw + yw + 6 <= w
    p.text_box(month, (x, y, w, header_h), main, weight="bold", size=size,
               align="l" if with_year else "m")
    if with_year:
        p.text_box(str(now.year), (x, y, w, header_h), accent, size=size, align="r")
    col = w / 7
    top = y + header_h + 2
    if show_letters:
        for i, ch in enumerate(letters):
            p.pixel_text(ch, round(x + col * i + col / 2), top, accent, "4x6",
                         anchor="mt")
        top += 8
    row_h = max(7, min(9, (y + h - top) // len(weeks)))
    for r, week in enumerate(weeks):
        for i, day in enumerate(week):
            if day is None:
                continue
            _day_cell(p, x + col * i + col / 2, top + r * row_h, day, now.day, day < now.day,
                      main, accent, col)


# =============================================================================
# Weather
# =============================================================================

def _title(text):
    return " ".join(wd.capitalize() for wd in (text or "").split())


def _temp(v):
    # A reading the feed left out shows as "--°", not "None°" or a KeyError.
    return f"{'--' if v is None else v}°"


def _no_weather(p, box, ctx, accent):
    forms = ["Add a location", "No location", "No data"] if not ctx.has_location else ["Loading"]
    box = inset(box, 1)
    msg = next((m for m in forms if p.fit_size(m, box, hi=11) >= min(box[3], 8)), forms[-1])
    p.text_box(msg, box, tp.tint(accent, 0.8), hi=11)


def _sun_times(wx):
    out = []
    for key in ("sunrise", "sunset"):
        try:
            dt = datetime.datetime.fromisoformat(wx[key])
            out.append(dt.strftime("%-I:%M"))
        except (KeyError, ValueError, TypeError):
            out.append("--")
    return out


def draw_weather(p, box, o, ctx):
    main, accent = colors(o, ctx)
    wx = ctx.weather
    box = pad(box)
    if not wx:
        _no_weather(p, box, ctx, accent)
        return
    view = o.get("view") or "now"
    mono = main if o.get("mono_icons") else None
    kind = wx.get("kind") or {"clear": "clear", "rain": "rain", "snow": "snow"}.get(
        wx.get("icon"), "cloud")
    x, y, w, h = box

    if view == "forecast":
        days = [d for d in wx.get("days") or [] if isinstance(d, dict)][:max(1, min(5, w // 25))]
        if not days:
            _no_weather(p, box, ctx, accent)
            return
        cols = split_h(box, [1] * len(days), gap=3)
        for i, (c, d) in enumerate(zip(cols, days)):
            try:
                name = "Today" if i == 0 else datetime.date.fromisoformat(d["date"]).strftime("%a")
            except (KeyError, TypeError, ValueError):
                name = "--"
            if p.fit_size(name, (0, 0, c[2], 9), weight="bold", hi=9) < 8:
                name = name[:3]
            if h < 40:
                # Short: the day over an icon-and-high pair, so the icon gets
                # real size instead of the leftovers between two text rows.
                label, rest = split_v(c, [8, c[3] - 9], gap=1)
                p.text_box(name, label, accent, weight="bold", hi=8)
                n = min(rest[3], round(c[2] * 0.5))
                icons.draw(p, d.get("kind", "cloud"), (c[0], rest[1] + (rest[3] - n) // 2, n, n),
                           mono)
                p.text_box(_temp(d.get("high")), (c[0] + n + 1, rest[1], c[2] - n - 1, rest[3]),
                           main, weight="bold", hi=min(12, rest[3]))
            else:
                rows = split_v(c, [11, max(8, c[3] - 24), 11], gap=1)
                p.text_box(name, rows[0], accent, weight="bold", hi=11)
                icons.draw(p, d.get("kind", "cloud"), rows[1], mono)
                p.text_box(f"{_temp(d.get('high'))} {_temp(d.get('low'))}", rows[2], main, weight="bold", hi=11)
        return

    if view == "sun":
        rise, sset = _sun_times(wx)
        arc_h = h - 10
        ar = min(w * 0.42, arc_h * 0.95)
        acx, acy = x + w / 2, y + 2 + ar
        try:
            sr = datetime.datetime.fromisoformat(wx["sunrise"]).timestamp()
            ss = datetime.datetime.fromisoformat(wx["sunset"]).timestamp()
            frac = (ctx.now.timestamp() - sr) / max(1, ss - sr)
        except (KeyError, ValueError, TypeError):
            frac = -1
        region = (x, y, w, h)

        def arc(d, s):
            d.arc(((acx - x - ar) * s, (acy - y - ar) * s, (acx - x + ar) * s, (acy - y + ar) * s),
                  180, 360, fill=255, width=max(s, round(s * 0.9)))
        p.shape(tp.tint(accent, 0.7), region, arc)
        p.hline(round(acx - ar - 3), round(acx + ar + 3), round(acy), tp.tint(accent, 0.5))
        if 0 <= frac <= 1:
            a = math.pi * (1 - frac)
            p.dot(round(acx + ar * math.cos(a)), round(acy - ar * math.sin(a)),
                  max(1, round(ar * 0.12)), icons.SUN if not mono else main)
        else:
            icons.draw(p, "night", (round(acx - ar * 0.35), round(acy - ar * 0.7),
                                    round(ar * 0.7), round(ar * 0.7)), mono)
        foot = (x, y + h - 9, w, 9)
        p.text_box("↑ " + rise, (foot[0], foot[1], w // 2, 9), main, hi=9, align="l")
        p.text_box(sset + " ↓", (foot[0] + w // 2, foot[1], w - w // 2, 9), main, hi=9,
                   align="r")
        return

    # "now" and "today": icon beside the temperature, extra lines underneath
    # the temperature as room allows.
    lines = []
    if view == "today" or o.get("conditions"):
        lines.append(_title(wx.get("condition")))
    if view == "today" and o.get("hilo", True):
        lines.append(f"H {_temp(wx.get('high'))}  L {_temp(wx.get('low'))}")
    if view == "today" and o.get("sun"):
        rise, sset = _sun_times(wx)
        lines.append(f"↑{rise}  ↓{sset}")

    if w >= h * 1.25:
        icon_n = min(h, round(w * 0.42))
        icon_box = (x, y + (h - icon_n) // 2, icon_n, icon_n)
        text_box = (x + icon_n + 2, y, w - icon_n - 2, h)
        line_h = 9 if h < 44 else 11
        room = max(0, (text_box[3] - 12) // (line_h + 1))
        lines = lines[:room]
        rows = split_v(text_box, [max(12, text_box[3] - len(lines) * (line_h + 1))]
                       + [line_h] * len(lines), gap=1)
        if not lines:
            # Icon and temperature alone: centre them as ONE group. Centring
            # the number in the space left over parked it far from its icon.
            size = p.fit_size("00°", text_box, hi=max(12, round(h * 0.62)))
            tw = tp.ink_size(_temp(wx.get("temp")), tp.LABEL_FAMILY, "regular", size)[0]
            gap = max(2, icon_n // 8)
            left = round(x + (w - icon_n - gap - tw) / 2)
            icons.draw(p, kind, (left, icon_box[1], icon_n, icon_n), mono)
            p.text(_temp(wx.get("temp")), left + icon_n + gap, round(y + h / 2), main, size,
                   anchor="lm")
            return
        icons.draw(p, kind, icon_box, mono)
        p.text_box(_temp(wx.get("temp")), rows[0], main, weight="regular",
                   align="l", sample="00°", hi=max(12, round(h * 0.62)))
        for row, text in zip(rows[1:], lines):
            p.text_box(text, row, accent, hi=line_h, align="l")
    else:
        rows = split_v(box, [3, 2] + ([1] if lines and h >= 44 else []), gap=1)
        icons.draw(p, kind, rows[0], mono)
        p.text_box(_temp(wx.get("temp")), rows[1], main, sample="00°", hi=max(10, round(h * 0.4)))
        if len(rows) > 2:
            p.text_box(lines[0], rows[2], accent, hi=10)


# =============================================================================
# Countdown
# =============================================================================

def draw_countdown(p, box, o, ctx):
    main, accent = colors(o, ctx)
    box = pad(box)
    cd = ctx.countdown(o.get("countdown_id"))
    if cd is None:
        p.text_box("Pick a countdown", inset(box, 1), tp.tint(accent, 0.8), hi=11)
        return
    label = (cd.get("label") or "Countdown").strip()
    rem = remaining_seconds(cd)
    if rem is None:
        value, unit = "--", ""
    elif rem <= 0:
        value, unit = "Today", ""
    elif rem < 86400:
        hrs, rest = divmod(int(rem), 3600)
        mins, secs = divmod(rest, 60)
        value, unit = f"{hrs}:{mins:02d}:{secs:02d}", ""
    else:
        days = int(rem // 86400)
        value, unit = str(days), "day" if days == 1 else "days"

    x, _, w, h = box
    if h < 26:
        p.text_box(f"{label}  {value} {unit}".strip(), box, main, hi=h)
        return
    rows = split_v(box, [1, 3], gap=1)
    p.text_box(label, rows[0], accent, weight="bold", hi=12)
    if unit and tp.ink_size(value, tp.LABEL_FAMILY, "regular", 12)[0] + 22 > w:
        # Too narrow to sit "days" beside the number: put it underneath.
        _, num, foot = split_v(box, [1.0, 2.2, 1.0], gap=1)
        p.text_box(label, rows[0], accent, weight="bold", hi=12)
        p.text_box(value, num, main, sample=tp.widest_digits(value))
        p.text_box(unit, foot, accent, hi=10)
        return
    if unit:
        unit_size = max(8, min(14, rows[1][3] // 3))
        uw = tp.ink_size(unit, tp.LABEL_FAMILY, tp.crisp_weight(unit_size, "regular"),
                         unit_size)[0] + 3
        vb = (rows[1][0], rows[1][1], rows[1][2] - uw, rows[1][3])
        size = p.fit_size(value, vb, weight="regular")
        vw, vh = tp.ink_size(value, tp.LABEL_FAMILY, "regular", size)
        left = round(x + (w - vw - uw) / 2)
        uw -= 3
        top = round(rows[1][1] + (rows[1][3] - vh) / 2)
        p.text(value, left, top, main, size, anchor="lt")
        p.text(unit, left + vw + 3, top + vh, accent, unit_size, anchor="lb")
    else:
        p.text_box(value, rows[1], main, sample=tp.widest_digits(value))


# =============================================================================
# Message
# =============================================================================

def _wrap(text, family, weight, size, width):
    """Greedy wrap -- used only to test whether text fits at all."""
    f = tp.font(family, weight, size)
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = (cur + " " + word).strip()
            if f.getlength(trial) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return [ln for ln in lines if ln] or [""]


def _line_w(words, fk, gap):
    """Width of a line set word by word on the INK of each word. Spacing by
    the font's advance widths left "Welcome home!" with no visible gap at
    small sizes (hinting moves the ink), and double gaps elsewhere."""
    return sum(tp.ink_size(wd, *fk)[0] for wd in words) + gap * (len(words) - 1)


def _balanced(words, n, fk, gap):
    """`words` split into `n` lines with the longest line as short as it can
    be, so a two-line sign is two similar lines rather than one long line and
    a stray word. Messages are short, so trying every split is cheap."""
    if n > len(words):
        return None
    best = None

    def walk(start, left, acc):
        nonlocal best
        if left == 1:
            lines = acc + [words[start:]]
            worst = max(_line_w(ln, fk, gap) for ln in lines)
            if best is None or worst < best[0]:
                best = (worst, lines)
            return
        for end in range(start + 1, len(words) - left + 2):
            walk(end, left - 1, acc + [words[start:end]])
    walk(0, n, [])
    return best


MESSAGE_MAX = 24   # px: past this a short message stops looking like a sign
MESSAGE_MARGIN = (7, 5)


def _gap(size):
    return max(4, round(size * 0.40))


def _fit_lines(paras, n, fam, wt, w, h):
    """The largest size at which the paragraphs fit in exactly `n` lines, as
    (size, weight, lines, line_h), or None."""
    if n < len(paras) or n > sum(len(p) for p in paras):
        return None
    for size in range(min(MESSAGE_MAX, h), 7, -1):
        weight = tp.crisp_weight(size, wt)
        fk = (fam, weight, size)
        asc, desc = tp.font(*fk).getmetrics()
        line_h = round((asc + desc) * 1.02)
        cap = tp.ink_size("H", *fk)[1]
        if line_h * (n - 1) + cap + desc > h:
            continue
        # Share the extra lines out: the longest paragraphs get them first.
        counts = [1] * len(paras)
        for _ in range(n - len(paras)):
            i = max((j for j in range(len(paras)) if counts[j] < len(paras[j])),
                    key=lambda j: _line_w(paras[j], fk, _gap(size)) / counts[j], default=None)
            if i is None:
                return None
            counts[i] += 1
        lines = []
        for words, c in zip(paras, counts):
            got = _balanced(words, c, fk, _gap(size))
            if not got or got[0] > w:
                break
            lines += got[1]
        else:
            return size, weight, lines, line_h
    return None


def _message_layout(text, fam, wt, w, h):
    """Fewest lines that still let the message be nearly as big as it can
    get: "Merry Christmas / from the Hannams" beats three ragged lines that
    are a pixel taller."""
    paras = [p.split() for p in text.split("\n") if p.split()]
    options = [o for o in (_fit_lines(paras, n, fam, wt, w, h) for n in range(1, 7)) if o]
    if not options:
        return None
    top = max(o[0] for o in options)
    return next(o for o in options if o[0] >= top * 0.8)


def draw_message(p, box, o, ctx):
    main, accent = colors(o, ctx)
    text = (o.get("text") or "").strip()
    mx, my = MESSAGE_MARGIN if box[2] >= 96 else (3, 2)
    box = inset(box, mx, my)
    if not text:
        p.text_box("Type a message", box, tp.tint(accent, 0.8), hi=11)
        return
    fam = o.get("font") or "classic"
    wt = o.get("weight") or "regular"
    x, y, w, h = box
    layout = _message_layout(text, fam, wt, w, h)
    if layout is None:
        # Too long to fit whole even small: keep the lines that fit and end
        # the last on an ellipsis, so it reads as cut short rather than lost.
        size = 8
        weight = tp.crisp_weight(size, wt)
        asc, desc = tp.font(fam, weight, size).getmetrics()
        line_h = asc + desc
        lines = _wrap(text, fam, weight, size, w)
        keep = max(1, h // line_h)
        cut = len(lines) > keep
        lines = lines[:keep]
        for i, ln in enumerate(lines):
            # A single word wider than the box is cut too, not just the
            # last line -- nothing may draw outside the message's cells.
            end = "…" if (cut and i == len(lines) - 1) else ""
            if end or tp.ink_size(ln, fam, weight, size)[0] > w:
                end = "…"
                while ln and tp.ink_size(ln + end, fam, weight, size)[0] > w:
                    ln = ln[:-1].rstrip()
            lines[i] = [ln + end]   # one 'word': set as a single run
    else:
        size, weight, lines, line_h = layout
    fk = (fam, weight, size)
    asc, desc = tp.font(*fk).getmetrics()
    gap = _gap(size)
    # Centre the block on what's actually lit: the first line's capitals down
    # to the last line's baseline, or its descenders if it has any.
    cap = tp.ink_size("H", *fk)[1]
    has_desc = any(ch in "gjpqy,;()" for ch in " ".join(lines[-1]))
    block = line_h * (len(lines) - 1) + cap + (round(desc * 0.8) if has_desc else 0)
    base0 = round(y + (h - block) / 2 + cap)
    align = o.get("align") or "m"
    for i, words in enumerate(lines):
        lw = _line_w(words, fk, gap)
        lx = round(x if align == "l" else x + (w - lw) / 2)
        base = base0 + i * line_h
        for word in words:
            m = tp.mask(word, *fk)
            if m is None:
                continue
            img, _, dy = m
            py = base - asc + dy
            p.img.paste(tuple(main), (lx, py, lx + img.width, py + img.height), img)
            lx += img.width + gap


# =============================================================================
# Team
# =============================================================================

def team_ref(value) -> tuple[str, str]:
    """"nfl:CLE" -> ("nfl", "CLE"). One string carries both, so the picker is
    one control rather than a sport menu that resets a team menu."""
    sport, _, abbrev = str(value or "").partition(":")
    if not abbrev:
        return "nfl", ""
    return sport.lower(), abbrev.upper()


def _pick_game(games, team):
    mine = [g for g in games if team in (g.away.abbrev, g.home.abbrev)]
    live = [g for g in mine if g.state == "live"]
    if live:
        return live[0]
    upcoming = sorted((g for g in mine if g.state == "pre"), key=lambda g: g.start_utc or "")
    finals = [g for g in mine if g.state == "final"]
    # A result from today beats a game four days out; otherwise look ahead.
    if finals and (not upcoming or _is_today(finals[-1])):
        return finals[-1]
    return upcoming[0] if upcoming else (finals[-1] if finals else None)


def _is_today(g):
    try:
        start = datetime.datetime.fromisoformat((g.start_utc or "").replace("Z", "+00:00"))
        return start.astimezone().date() == datetime.datetime.now().astimezone().date()
    except ValueError:
        return False


def _when(g):
    """Longest first: the widget uses the first that fits its width."""
    try:
        start = datetime.datetime.fromisoformat((g.start_utc or "").replace("Z", "+00:00"))
        local = start.astimezone()
    except (ValueError, OverflowError):   # OverflowError: a year-1 placeholder
        return [g.status_detail or ""]
    today = datetime.datetime.now().astimezone().date()
    clock = f"{local.strftime('%-I:%M')}{'a' if local.hour < 12 else 'p'}"
    if local.date() == today:
        return [f"Today {clock}", clock]
    if local.date() == today + datetime.timedelta(days=1):
        return [f"Tomorrow {clock}", f"Tmrw {clock}", local.strftime("%a ") + clock, clock]
    return [local.strftime("%a %b %-d ") + clock, local.strftime("%a ") + clock,
            local.strftime("%a %-d")]


def _team_row(p, box, g, side, main, accent, show_logo, winner):
    team = g.away if side == "away" else g.home
    x, y, w, h = box
    tx = x
    if show_logo and h >= 12:
        size = 16 if h >= 16 else None
        if size:
            pixels = logos.logo(g.sport, logos.key_for(g, side), size)
            if pixels:
                px = p.img.load()
                oy = y + (h - size) // 2
                for dx, dy, rgb in pixels:
                    if 0 <= x + dx < p.img.width and 0 <= oy + dy < p.img.height:
                        px[x + dx, oy + dy] = rgb
                tx = x + size + 3
    if not show_logo or tx == x:
        p.rect((x, y + 1, 2, max(1, h - 2)), team.color)
        tx = x + 5
    col = main if winner in (None, side) else tp.tint(main, 0.55)
    size = min(h, 15)
    p.text_box(team.abbrev, (tx, y, w - (tx - x) - 20, h), col, weight="bold", hi=size,
               align="l")
    if g.state != "pre":
        p.text_box(str(team.score), (x + w - 22, y, 22, h), col, weight="bold", hi=size,
                   align="r")


def _blit_logo(p, g, side, x, y, size):
    pixels = logos.logo(g.sport, logos.key_for(g, side), size)
    if not pixels:
        return False
    px = p.img.load()
    for dx, dy, rgb in pixels:
        if 0 <= x + dx < p.img.width and 0 <= y + dy < p.img.height:
            px[x + dx, y + dy] = rgb
    return True


def _team_wide(p, box, g, main, accent, ctx, show_logo, winner, status):
    """A wide slot reads like a scoreboard: AWAY 10 - 36 HOME, status under.

    Stacking the two teams in a 128 x 32 strip left a 10px score in a sea of
    black; side by side, the same strip carries big numbers and the logos.
    Each half is measured -- logo, name, gap, score -- so nothing touches.
    """
    x, w = box[0], box[2]
    top, foot = split_v(box, [3, 1.15], gap=1)
    mh = top[3]
    cx = x + w // 2
    half = w // 2 - 6
    names = (g.away.abbrev, g.home.abbrev)

    def layout(lg):
        """(score size, name size) with a logo of `lg` px, or None if the
        names can't be read beside scores of any reasonable size."""
        for size in range(min(24, tp.fit("00", tp.LABEL_FAMILY, "bold", half // 2, mh)), 9, -1):
            score_w = max(tp.ink_size(str(t.score), tp.LABEL_FAMILY, "bold", size)[0]
                          for t in (g.away, g.home))
            room = half - score_w - 6 - (lg + 3 if lg else 6)
            name = min(size, 16, min(tp.fit(n, tp.LABEL_FAMILY, "bold", max(1, room), mh)
                                     for n in names))
            if name >= min(12, mh - 2, round(size * 0.62)):
                return size, name
        return None

    choices = ([28, 16, 0] if mh >= 28 else [16, 0] if mh >= 16 else [0]) if show_logo else [0]
    logo, size, name_size = 0, 10, 8
    for lg in choices:
        fit = layout(lg)
        if fit:
            logo, (size, name_size) = lg, fit
            break

    for side, sign in (("away", -1), ("home", 1)):
        team = g.away if side == "away" else g.home
        col = main if winner in (None, side) else tp.tint(main, 0.5)
        p.text(str(team.score), cx + sign * 6, top[1] + mh // 2, col, size, weight="bold",
               anchor=("r" if sign < 0 else "l") + "m")
        edge = x if sign < 0 else x + w
        drawn = logo and _blit_logo(p, g, side, edge if sign < 0 else edge - logo,
                                    top[1] + (mh - logo) // 2, logo)
        if drawn:
            edge -= sign * (logo + 3)
        else:
            p.rect((edge if sign < 0 else edge - 3, top[1] + 2, 3, max(1, mh - 4)), team.color)
            edge -= sign * 6
        p.text(team.abbrev, edge, top[1] + mh // 2, col, name_size, weight="bold",
               anchor=("l" if sign < 0 else "r") + "m")
    p.rect((cx - 2, top[1] + mh // 2, 4, 1), accent)
    p.text_box(status, foot, ctx.highlight if g.state == "live" else accent, hi=10)


def draw_team(p, box, o, ctx):
    main, accent = colors(o, ctx)
    sport, team = team_ref(o.get("team"))
    box = pad(box)
    w, h = box[2], box[3]
    if not team:
        p.text_box("Pick a team", box, tp.tint(accent, 0.8), hi=11)
        return
    g = _pick_game(ctx.games(sport), team)
    if g is None:
        p.text_box(f"{team}  No games", box, tp.tint(accent, 0.8), hi=11)
        return
    show_logo = o.get("logos", True)

    if g.state == "pre":
        home = g.home.abbrev == team
        opp = g.away if home else g.home
        rows = split_v(box, [2, 3, 2] if h >= 30 else [0, 3, 2], gap=1)
        if rows[0]:
            p.text_box("Next game", rows[0], accent, weight="bold", hi=10)
        p.text_box(f"{team} {'vs' if home else '@'} {opp.abbrev}", rows[1], main,
                   weight="bold", hi=18)
        forms = _when(g)
        when = next((t for t in forms if p.fit_size(t, rows[2], hi=10) >= min(rows[2][3], 8)),
                    forms[-1])
        p.text_box(when, rows[2], accent, hi=10)
        return

    winner = None
    scores = (g.away.score, g.home.score)
    # A score the feed hasn't filled in is None, and None > 3 raises.
    if (g.state == "final" and all(isinstance(s, (int, float)) for s in scores)
            and scores[0] != scores[1]):
        winner = "away" if scores[0] > scores[1] else "home"
    status = "Final" if g.state == "final" else " ".join(
        str(bit) for bit in (g.period, (g.detail or {}).get("clock")) if bit)

    if h < 26:
        # A strip: one line, scoreboard style.
        line = f"{g.away.abbrev} {g.away.score} – {g.home.score} {g.home.abbrev}"
        rows = split_h(box, [3, 1.3], gap=3)
        p.text_box(line, rows[0], main, weight="bold", hi=h, align="l")
        p.text_box(status, rows[1], ctx.highlight if g.state == "live" else accent,
                   hi=min(h, 10), align="r")
        return
    if w >= h * 2.6:
        _team_wide(p, box, g, main, accent, ctx, show_logo, winner, status)
        return
    rows = split_v(box, [3, 3, 2], gap=1)
    _team_row(p, rows[0], g, "away", main, accent, show_logo, winner)
    _team_row(p, rows[1], g, "home", main, accent, show_logo, winner)
    # "3RD 7:41" when it fits, "3RD" when it doesn't -- never "3RD 7:4".
    if p.fit_size(status, rows[2], hi=10) < min(rows[2][3], 8) and g.period:
        status = g.period
    p.text_box(status, rows[2], ctx.highlight if g.state == "live" else accent, hi=10,
               align="l")


# =============================================================================
# Registry
# =============================================================================

WIDGETS = {
    "clock": {
        "label": "Clock", "min": (2, 1), "size": (8, 4), "draw": draw_clock,
        "options": [
            choice("style", "Style", [("digital", "Digital"), ("analog", "Analog"),
                                      ("segment", "Segment")], "digital"),
            choice("font", "Font", FAMILY_CHOICES, "classic", when={"style": "digital"}),
            choice("weight", "Weight", WEIGHT_CHOICES, "regular", when={"style": "digital"}),
            toggle("seconds", "Seconds"),
            toggle("hour24", "24-hour", when={"style": ["digital", "segment"]}),
            toggle("ampm", "AM / PM", True, when={"style": "digital"}),
            toggle("date", "Date"),
            toggle("dial_time", "Time on the dial", when={"style": "analog"}),
            choice("size", "Size", SIZE_CHOICES, "100"),
            COLOR_OPT,
        ],
    },
    "date": {
        "label": "Date", "min": (2, 1), "size": (4, 2), "draw": draw_date,
        "options": [
            choice("style", "Layout", [("auto", "Auto"), ("stack", "Stacked"),
                                       ("line", "One line")], "auto"),
            COLOR_OPT,
        ],
    },
    "calendar": {
        "label": "Calendar", "min": (4, 1), "size": (4, 4), "draw": draw_calendar,
        "options": [
            choice("week_start", "Week starts", [("sunday", "Sunday"), ("monday", "Monday")],
                   "sunday"),
            COLOR_OPT,
        ],
    },
    "weather": {
        "label": "Weather", "min": (2, 1), "size": (4, 2), "draw": draw_weather,
        "options": [
            choice("view", "Show", [("now", "Now"), ("today", "Today"),
                                    ("forecast", "Forecast"), ("sun", "Sun")], "now"),
            toggle("conditions", "Conditions", when={"view": "now"}),
            toggle("hilo", "High / low", True, when={"view": "today"}),
            toggle("sun", "Sunrise / sunset", when={"view": "today"}),
            toggle("mono_icons", "Tint icons"),
            COLOR_OPT,
        ],
    },
    "countdown": {
        "label": "Countdown", "min": (2, 1), "size": (4, 2), "draw": draw_countdown,
        "options": [
            {"key": "countdown_id", "label": "Countdown", "type": "countdown",
             "default": None, "when": None},
            COLOR_OPT,
        ],
    },
    "message": {
        "label": "Message", "min": (2, 1), "size": (8, 2), "draw": draw_message,
        "options": [
            {"key": "text", "label": "Message", "type": "text", "default": "", "when": None},
            choice("font", "Font", FAMILY_CHOICES, "classic"),
            choice("weight", "Weight", WEIGHT_CHOICES, "regular"),
            choice("align", "Align", [("m", "Centre"), ("l", "Left")], "m"),
            COLOR_OPT,
        ],
    },
    "team": {
        "label": "Team", "min": (3, 1), "size": (4, 2), "draw": draw_team,
        "options": [
            {"key": "team", "label": "Team", "type": "team", "default": "", "when": None},
            toggle("logos", "Logos", True),
            COLOR_OPT,
        ],
    },
}

def _draw_design(p, box, o, ctx):
    from . import designs
    designs.draw(p, box, o, ctx)


def _design_choices():
    from . import designs
    return [(k, v[0]) for k, v in designs.DESIGNS.items()]


# A finished full-panel clock (see designs.py). Not offered as a widget to
# place: the wall makes it from the owner's design choice.
WIDGETS["design"] = {
    "label": "Clock design", "min": (8, 4), "size": (8, 4), "draw": _draw_design,
    "options": [
        choice("design", "Design", _design_choices(), "classic"),
        toggle("hour24", "24-hour"),
        toggle("seconds", "Seconds"),
        toggle("dial_time", "Time on the dial"),
    ],
}
KINDS = tuple(WIDGETS)


def defaults(kind: str) -> dict:
    return {opt["key"]: opt["default"] for opt in WIDGETS[kind]["options"]}


def granularity(kind: str, o: dict, ctx) -> int:
    """How often this widget's picture changes, in seconds."""
    if kind in ("clock", "design") and o.get("seconds"):
        return 1
    if kind == "countdown":
        cd = ctx.countdown(o.get("countdown_id"))
        rem = remaining_seconds(cd) if cd else None
        if rem is not None and 0 < rem < 86400:
            return 1
    return 60


def schema() -> list:
    """What the control center needs to build an editor for each widget."""
    return [{"key": k, "label": v["label"], "min": list(v["min"]), "size": list(v["size"]),
             "options": v["options"]} for k, v in WIDGETS.items()]
