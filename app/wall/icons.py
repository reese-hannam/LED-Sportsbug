"""Weather icons, drawn as anti-aliased shapes at whatever size the widget has.

Multicolour on purpose -- an amber sun and a blue raindrop are read before a
single word is, which matters on a wall across the room. `mono` swaps every
layer for one colour, for faces that want everything in their own tint.
"""

SUN = (255, 186, 40)
MOON = (236, 228, 196)
CLOUD = (226, 232, 240)
CLOUD_BACK = (140, 148, 162)
RAIN = (70, 150, 255)
SNOW = (220, 238, 255)
BOLT = (255, 212, 50)
FOG = (168, 174, 186)
BLACK = (0, 0, 0)

KINDS = ("clear", "night", "partly", "partly_night", "cloud", "fog", "rain", "snow", "storm")


def _sun(p, box, cx, cy, r, color):
    import math
    x, y = box[0], box[1]

    def fn(d, s):
        ox, oy = (cx - x) * s, (cy - y) * s
        core = r * 0.52 * s
        d.ellipse((ox - core, oy - core, ox + core, oy + core), fill=255)
        ray_w = max(s, round(r * 0.16 * s))
        for i in range(8):
            a = i * math.pi / 4
            r0, r1 = r * 0.74 * s, r * 1.0 * s
            d.line((ox + r0 * math.cos(a), oy + r0 * math.sin(a),
                    ox + r1 * math.cos(a), oy + r1 * math.sin(a)), fill=255, width=ray_w)
    p.shape(color, box, fn)


def _moon(p, box, cx, cy, r, color):
    x, y, _, _ = box

    def fn(d, s):
        ox, oy = (cx - x) * s, (cy - y) * s
        rr = r * 0.8 * s
        d.ellipse((ox - rr, oy - rr, ox + rr, oy + rr), fill=255)
        sx, sy = ox + rr * 0.55, oy - rr * 0.45
        d.ellipse((sx - rr * 0.85, sy - rr * 0.85, sx + rr * 0.85, sy + rr * 0.85), fill=0)
    p.shape(color, box, fn)


def _cloud(p, box, cx, cy, size, color, gap=True):
    """A cloud centred on (cx, cy), `size` wide. Drawn twice when `gap`: once
    slightly fat in black to cut a clean edge out of whatever's behind it."""
    x, y, _, _ = box

    def puffs(d, s, grow):
        ox, oy = (cx - x) * s, (cy - y) * s
        u = size * s
        g = grow * s
        for px, py, pr in ((-0.20, 0.05, 0.20), (0.02, -0.08, 0.26), (0.24, 0.07, 0.17)):
            d.ellipse((ox + px * u - pr * u - g, oy + py * u - pr * u - g,
                       ox + px * u + pr * u + g, oy + py * u + pr * u + g), fill=255)
        d.rounded_rectangle((ox - 0.40 * u - g, oy + 0.02 * u - g,
                             ox + 0.41 * u + g, oy + 0.25 * u + g),
                            radius=0.12 * u + g, fill=255)
    if gap:
        p.shape(BLACK, box, lambda d, s: puffs(d, s, max(1.0, size * 0.06)))
    p.shape(color, box, lambda d, s: puffs(d, s, 0))


def draw(p, kind: str, box, mono=None):
    """Draw icon `kind` centred in the square that fits `box`."""
    x, y, w, h = box
    n = min(w, h)
    cx, cy = x + w / 2, y + h / 2
    c = (lambda col: mono or col)

    if kind == "clear":
        _sun(p, box, cx, cy, n * 0.46, c(SUN))
    elif kind == "night":
        _moon(p, box, cx, cy, n * 0.48, c(MOON))
    elif kind in ("partly", "partly_night"):
        if kind == "partly":
            _sun(p, box, cx - n * 0.14, cy - n * 0.14, n * 0.30, c(SUN))
        else:
            _moon(p, box, cx - n * 0.12, cy - n * 0.16, n * 0.32, c(MOON))
        _cloud(p, box, cx + n * 0.06, cy + n * 0.10, n * 0.86, c(CLOUD))
    elif kind == "cloud":
        _cloud(p, box, cx + n * 0.14, cy - n * 0.20, n * 0.66, c(CLOUD_BACK), gap=False)
        _cloud(p, box, cx - n * 0.06, cy + n * 0.10, n * 0.84, c(CLOUD))
    elif kind == "fog":
        def bars(d, s):
            t = max(s, round(n * 0.10 * s))
            for i, (a, b) in enumerate(((0.16, 0.84), (0.06, 0.70), (0.26, 0.94))):
                yy = (cy - y - n * 0.24 + i * n * 0.24) * s
                d.line(((cx - x - n / 2 + a * n) * s, yy, (cx - x - n / 2 + b * n) * s, yy),
                       fill=255, width=t)
        p.shape(c(FOG), box, bars)
    else:
        # Rain, snow and storms all hang below a cloud.
        _cloud(p, box, cx, cy - n * 0.14, n * 0.90, c(CLOUD))
        top = cy + n * 0.16

        if kind == "rain":
            def drops(d, s):
                t = max(s, round(n * 0.08 * s))
                for dx in (-0.22, 0.0, 0.22):
                    x0 = (cx - x + dx * n) * s
                    d.line((x0, (top - y) * s, x0 - n * 0.07 * s, (top - y + n * 0.24) * s),
                           fill=255, width=t)
            p.shape(c(RAIN), box, drops)
        elif kind == "snow":
            def flakes(d, s):
                rr = max(0.6, n * 0.055) * s
                for dx, dy in ((-0.22, 0.06), (0.0, 0.20), (0.22, 0.06)):
                    ox, oy = (cx - x + dx * n) * s, (top - y + dy * n) * s
                    d.ellipse((ox - rr, oy - rr, ox + rr, oy + rr), fill=255)
            p.shape(c(SNOW), box, flakes)
        else:
            def bolt(d, s):
                ox, oy = (cx - x) * s, (top - y - n * 0.06) * s
                u = n * s
                d.polygon(((ox + 0.06 * u, oy), (ox - 0.12 * u, oy + 0.20 * u),
                           (ox + 0.0 * u, oy + 0.20 * u), (ox - 0.08 * u, oy + 0.36 * u),
                           (ox + 0.14 * u, oy + 0.13 * u), (ox + 0.02 * u, oy + 0.13 * u)),
                          fill=255)
            p.shape(c(BOLT), box, bolt)
