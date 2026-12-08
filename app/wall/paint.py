"""The drawing surface wall faces are composed on.

A face is drawn into an ordinary 128x64 RGB image first and only then copied
to the panel. That buys three things the canvas can't give:

  * anti-aliasing -- text and shapes blend into what's under them,
  * a cached result -- the image only changes when the minute (or second)
    does, so the 30fps loop copies a finished picture instead of redrawing,
  * a preview -- the control center can be sent the exact image the panel
    shows, before it's ever on the wall.
"""

from PIL import Image, ImageDraw

from ..render import bigtext
from . import type as tp

W, H = 128, 64
SS = 4   # supersampling factor for anti-aliased shapes


def _rgb(color, fallback=(255, 255, 255)) -> tuple:
    try:
        r, g, b = (max(0, min(255, int(v))) for v in color)
        return r, g, b
    except (TypeError, ValueError, OverflowError):
        return fallback


class Painter:
    def __init__(self, width: int = W, height: int = H):
        self.img = Image.new("RGB", (width, height))

    # -- text ---------------------------------------------------------------

    def text(self, text, x, y, color, size, family=tp.LABEL_FAMILY, weight="regular",
             anchor="lt"):
        """Draw at a fixed size. `anchor` is two letters, horizontal then
        vertical: l/m/r and t/m/b, measured on the INK box."""
        weight = tp.crisp_weight(size, weight)
        m = tp.mask(text, family, weight, size)
        if m is None:
            return 0, 0
        img, _, _ = m
        w, h = img.size
        ax, ay = anchor[0], anchor[1]
        x0 = x - (w // 2 if ax == "m" else w if ax == "r" else 0)
        y0 = y - (h // 2 if ay == "m" else h if ay == "b" else 0)
        self.img.paste(tuple(color), (int(x0), int(y0), int(x0) + w, int(y0) + h), img)
        return w, h

    def fit_size(self, text, box, family=tp.LABEL_FAMILY, weight="regular",
                 lo=6, hi=72, sample=None) -> int:
        _, _, bw, bh = box
        size = tp.fit(sample or text, family, weight, int(bw), int(bh), lo, hi)
        if size < tp.CRISP_BELOW and tp.crisp_weight(size, weight) != weight:
            # Crisp text is drawn heavier (see crisp_weight), so it's wider:
            # re-fit at the weight it will actually be drawn in.
            size = tp.fit(sample or text, family, tp.crisp_weight(size, weight),
                          int(bw), int(bh), lo, min(hi, size))
        return size

    def text_box(self, text, box, color, family=tp.LABEL_FAMILY, weight="regular",
                 align="m", valign="m", lo=6, hi=72, sample=None, size=None):
        """Draw `text` as large as fits inside (x, y, w, h).

        Text that won't fit even at `lo` is trimmed from the end rather than
        overflowing -- centred overflow loses both ends at once and reads as
        broken rather than truncated.
        """
        x, y, bw, bh = box
        if not text or bw <= 0 or bh <= 0:
            return 0
        size = size or self.fit_size(text, box, family, weight, lo, hi, sample)
        weight = tp.crisp_weight(size, weight)
        while len(text) > 1 and tp.ink_size(text, family, weight, size)[0] > bw:
            text = text[:-2].rstrip() + "…" if len(text) > 2 else text[:-1]
        ax = {"l": x, "m": x + bw / 2, "r": x + bw}[align]
        ay = {"t": y, "m": y + bh / 2, "b": y + bh}[valign]
        self.text(text, round(ax), round(ay), color, size, family, weight,
                  anchor=align + valign)
        return size

    def pixel_text(self, text, x, y, color, font="4x6", anchor="lt"):
        """The bitmap fonts, for text too small for any outline face -- the
        digits of a month calendar. `y` is the top of the ink."""
        box = bigtext.ink_box(font, text)
        if box is None:
            return
        x0, y0, x1, y1 = box
        w = x1 - x0 + 1
        h = y1 - y0 + 1
        if anchor[0] == "m":
            x -= w // 2
        elif anchor[0] == "r":
            x -= w
        if anchor[1] == "m":
            y -= h // 2
        elif anchor[1] == "b":
            y -= h
        px = self.img.load()
        for gx, gy in bigtext._pixels(font, text):
            tx, ty = x + gx - x0, y + gy - y0
            if 0 <= tx < self.img.width and 0 <= ty < self.img.height:
                px[tx, ty] = tuple(color)

    # -- shapes -------------------------------------------------------------

    def shape(self, color, box, draw_fn):
        """Anti-aliased shapes inside `box`. `draw_fn(d, s)` draws on an 'L'
        mask `s` times the size, in that scaled space; it's shrunk back down
        and used to blend `color` in."""
        x, y, w, h = (int(v) for v in box)
        if w <= 0 or h <= 0:
            return
        big = Image.new("L", (w * SS, h * SS), 0)
        draw_fn(ImageDraw.Draw(big), SS)
        small = big.resize((w, h), Image.Resampling.BOX)
        self.img.paste(tuple(color), (x, y, x + w, y + h), small)

    def rect(self, box, color):
        x, y, w, h = (int(v) for v in box)
        if w > 0 and h > 0:
            # Team colours reach here straight from the feed, and may be
            # missing or out of range -- clamp rather than fail the widget.
            self.img.paste(_rgb(color), (x, y, x + w, y + h))

    def rounded(self, box, radius, color):
        w, h = box[2], box[3]
        self.shape(color, box, lambda d, s: d.rounded_rectangle(
            (0, 0, w * s - 1, h * s - 1), radius=radius * s, fill=255))

    def hline(self, x0, x1, y, color):
        self.rect((x0, y, x1 - x0 + 1, 1), color)

    def dot(self, cx, cy, r, color):
        self.shape(color, (cx - r - 1, cy - r - 1, 2 * r + 3, 2 * r + 3),
                   lambda d, s: d.ellipse(((1) * s, (1) * s, (2 * r + 2) * s,
                                           (2 * r + 2) * s), fill=255))

    # -- output -------------------------------------------------------------

    def lit(self):
        """Every non-black pixel as (x, y, r, g, b) -- what gets copied to the
        panel each frame. Black is skipped: the canvas is already cleared."""
        data = self.img.load()
        out = []
        for y in range(self.img.height):
            for x in range(self.img.width):
                r, g, b = data[x, y]
                if r | g | b:
                    out.append((x, y, r, g, b))
        return out
