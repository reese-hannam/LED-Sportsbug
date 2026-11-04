"""Draw the home-screen icons: the panel's own look, LED dots on black.

    .venv/bin/python tools/app_icons.py

Writes app/web/static/icons/. The mark is drawn on a small dot grid, the way
the panel would show it, then each dot is painted as a round LED. The art
stays inside the middle 80% so Android's mask can't clip it; iOS rounds the
corners itself, so the square is left full-bleed and opaque.
"""

import os
import sys

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MATRIX_EMULATE", "1")

from app.render import bigtext  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app", "web", "static", "icons")
GRID = 24          # LEDs across the icon
AMBER = (255, 164, 43)
WHITE = (245, 246, 248)
LIVE = (255, 72, 77)


def mark() -> Image.Image:
    """The art at one pixel per LED: a score bug -- two team bars, two
    scores, and a live dot."""
    img = Image.new("RGB", (GRID, GRID))
    d = ImageDraw.Draw(img)
    # Team colour bars
    d.rectangle((4, 5, 5, 10), fill=(255, 110, 30))
    d.rectangle((4, 13, 5, 18), fill=(60, 120, 255))
    # Scores in the panel's own 4x6 font: one LED per pixel, as on the wall
    px = img.load()
    for text, top in (("24", 5), ("17", 13)):
        x0, y0, x1, _ = bigtext.ink_box("4x6", text)
        for gx, gy in bigtext._pixels("4x6", text):
            px[20 - (x1 - x0 + 1) + gx - x0, top + gy - y0] = WHITE
    # The amber rule a scoreboard strip sits under, and a live dot
    d.line((4, 21, 19, 21), fill=AMBER)
    d.point((19, 2), fill=LIVE)
    return img


def render(size: int) -> Image.Image:
    art = mark()
    bg = Image.new("RGB", (size, size), (10, 11, 13))
    pitch = size * 0.8 / GRID
    off = size * 0.1
    r = pitch * 0.40
    glow = Image.new("RGB", (size, size))
    gd = ImageDraw.Draw(glow)
    dots = ImageDraw.Draw(bg)
    px = art.load()
    for y in range(GRID):
        for x in range(GRID):
            cx, cy = off + (x + .5) * pitch, off + (y + .5) * pitch
            c = px[x, y]
            if c == (0, 0, 0):
                dots.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(34, 36, 42))
            else:
                gd.ellipse((cx - r * 1.6, cy - r * 1.6, cx + r * 1.6, cy + r * 1.6), fill=c)
                dots.ellipse((cx - r, cy - r, cx + r, cy + r), fill=c)
    # A soft halo around the lit LEDs, the way they bloom on the real panel:
    # the blurred colour shows only in the black between dots.
    glow = Image.eval(glow.filter(ImageFilter.GaussianBlur(pitch * 0.7)), lambda v: v // 3)
    lit = bg.convert("L").point(lambda v: 255 if v > 60 else 0)
    return Image.composite(bg, Image.blend(bg, glow, 0.5), lit)

def main():
    os.makedirs(OUT, exist_ok=True)
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192),
                       ("icon-512.png", 512), ("favicon-32.png", 32)):
        render(size).save(os.path.join(OUT, name))
        print("wrote", name)


if __name__ == "__main__":
    main()
