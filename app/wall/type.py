"""Real typefaces on the panel.

The v1 lifestyle screens grew bitmap fonts by whole-pixel multiples, which is
why a big clock came out as chunky blocks. These are TrueType faces rendered
at the exact pixel size the box allows, two ways:

  * LARGE text is anti-aliased. At 20+ pixels tall a softened edge reads as
    a smooth curve from across a room -- it's what makes a clock look drawn
    rather than assembled.
  * SMALL text is rendered crisp (hinted, one bit per pixel). Below ~15px an
    anti-aliased edge stops looking smooth and starts looking out of focus,
    and on an LED a half-lit pixel is just a dim dot.

Everything is cached: a clock's text changes once a second at most, and the
render loop runs at 30fps.
"""

import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

TTF_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "assets", "fonts", "ttf",
)

# Each family's file and how to reach a weight. Variable fonts take a `wght`
# axis value; Barlow ships as separate static files instead.
FAMILIES = {
    "classic": {"label": "Classic", "file": "Outfit[wght].ttf", "axis": True},
    "tall": {"label": "Tall", "files": {"light": "BarlowCondensed-Medium.ttf",
                                        "regular": "BarlowCondensed-Medium.ttf",
                                        "bold": "BarlowCondensed-SemiBold.ttf"}},
    "rounded": {"label": "Rounded", "file": "Nunito[wght].ttf", "axis": True},
    "serif": {"label": "Serif", "file": "DMSerifDisplay-Regular.ttf"},
}
FAMILY_KEYS = tuple(FAMILIES)
WEIGHTS = {"light": 300, "regular": 450, "medium": 580, "bold": 680}
# What the editor offers. "medium" exists for crisp small text, below.
WEIGHT_KEYS = ("light", "regular", "bold")

# The face small supporting text is set in, whatever the clock uses. One
# family for labels across every widget is what makes a face read as designed.
LABEL_FAMILY = "classic"

# Below this many pixels tall, glyphs are drawn crisp rather than smoothed.
CRISP_BELOW = 15


@lru_cache(maxsize=256)
def font(family: str, weight: str, size: int) -> ImageFont.FreeTypeFont:
    spec = FAMILIES.get(family) or FAMILIES["classic"]
    if "files" in spec:
        path = spec["files"].get(weight) or spec["files"]["regular"]
        return ImageFont.truetype(os.path.join(TTF_DIR, path), size)
    f = ImageFont.truetype(os.path.join(TTF_DIR, spec["file"]), size)
    if spec.get("axis"):
        try:
            f.set_variation_by_axes([WEIGHTS.get(weight, WEIGHTS["regular"])])
        except Exception:  # noqa: BLE001, S110
            # A FreeType without variation support still draws the default
            # instance -- a lighter clock is better than no clock.
            pass
    return f


@lru_cache(maxsize=2048)
def mask(text: str, family: str, weight: str, size: int):
    """The ink of `text` as an 'L' image cropped to what's actually lit, plus
    where that crop sits relative to the pen origin -- (img, dx, dy).

    Cropped to the INK rather than the font's nominal box so centring is done
    on what you see. "10:42" has no descenders, and centring on a box that
    reserves room for them leaves the time visibly high.
    """
    if not text:
        return None
    f = font(family, weight, size)
    x0, y0, x1, y1 = f.getbbox(text)
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    # Generous margins, then crop to what was really drawn: hinted one-bit
    # glyphs can land a pixel or two outside the box FreeType reports, and a
    # tight canvas silently shaved the last digit of a date.
    m = 2 + size // 3
    img = Image.new("L", (w + 2 * m, h + 2 * m), 0)
    d = ImageDraw.Draw(img)
    d.fontmode = "1" if size < CRISP_BELOW else "L"
    d.text((m - x0, m - y0), text, font=f, fill=255)
    box = img.getbbox()
    if box is None:
        return None
    return img.crop(box), x0 - m + box[0], y0 - m + box[1]


def ink_size(text: str, family: str, weight: str, size: int) -> tuple[int, int]:
    m = mask(text, family, weight, size)
    return (0, 0) if m is None else m[0].size


@lru_cache(maxsize=1024)
def fit(text: str, family: str, weight: str, max_w: int, max_h: int,
        lo: int = 6, hi: int = 72) -> int:
    """The largest pixel size whose ink fits max_w x max_h.

    Ink height grows with size but not perfectly linearly once hinting rounds
    each glyph, so this walks down from the top rather than bisecting.
    """
    hi = min(hi, max(lo, int(max_h * 1.6) + 2))
    for size in range(hi, lo - 1, -1):
        w, h = ink_size(text, family, weight, size)
        if w <= max_w and h <= max_h:
            return size
    return lo


@lru_cache(maxsize=64)
def _widest_digit(family: str, weight: str) -> str:
    f = font(family, weight, 40)
    return max("0123456789", key=lambda d: f.getlength(d))


def widest_digits(text: str, family: str = "classic", weight: str = "regular") -> str:
    """`text` with every digit swapped for the font's widest one.

    Sizing a clock by its current time made it shrink and grow as the digits
    changed -- 11:11 fits bigger than 10:48. Sizing by the widest version of
    the same shape keeps it put all day. Which digit is widest depends on the
    face: a 0 in Outfit, a 2 or a 4 in the serif and rounded ones -- assuming
    0 everywhere let 2:47 PM run off the edge.
    """
    widest = _widest_digit(family, weight)
    return "".join(widest if ch.isdigit() else ch for ch in text)


def tint(color, amount: float):
    """A colour scaled toward black -- for secondary text and furniture."""
    return tuple(max(0, min(255, round(c * amount))) for c in color)


def crisp_weight(size: int, weight: str) -> str:
    """Small crisp text is drawn no lighter than medium.

    A one-bit glyph has no grey to fall back on: at 9px a light stroke is a
    single pixel wide and breaks up into dots on an LED. Medium keeps every
    stroke solid without the letters closing up.
    """
    if size < CRISP_BELOW and weight in ("light", "regular"):
        return "medium"
    return weight
