"""Draw the sports screens' looks to PNGs for the control center's pickers.

The real renderers draw with the matrix library's text calls, which on the Pi
only accept the real canvas -- so the server can't render a sports screen on
request the way it does a wall face. These are drawn once, on a laptop, from
sample games, and shipped as static files:

    .venv/bin/python tools/look_images.py

Rerun it after changing schedule_bug.py or final_bug.py.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MATRIX_EMULATE", "1")

from PIL import Image  # noqa: E402

from app.render import final_bug, logos, nfl_bug, schedule_bug  # noqa: E402
from app.sources.base import FINAL, LIVE, PRE, Game, Team  # noqa: E402
from app.sources.colors import team_color  # noqa: E402
from tools.preview import PreviewCanvas  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app", "web", "static", "looks")


def team(abbrev, score=0, record=""):
    return Team(abbrev, score, team_color("nfl", abbrev), record=record)


def main():
    logos.set_enabled({"nfl": True})
    os.makedirs(OUT, exist_ok=True)
    pre = Game("pre", "nfl", team("CLE", record="5-3"), team("PIT", record="6-2"), state=PRE,
               start_utc="2026-11-08T18:00:00Z", detail={"spread": "PIT -3.5"})
    live = Game("live", "nfl", team("CLE", 17), team("PIT", 24), state=LIVE, period="3RD",
                detail={"clock": "5:32", "down_distance": "1st & 10", "yardline": "PIT 35",
                        "possession": "PIT"})
    final = Game("final", "nfl", team("BAL", 10), team("BUF", 36), state=FINAL, period="F",
                 start_utc="2026-11-02T18:00:00Z")
    shots = {
        "rows": lambda c: schedule_bug.draw(c, pre, "rows"),
        "matchup": lambda c: schedule_bug.draw(c, pre, "matchup"),
        "live": lambda c: nfl_bug.draw(c, live),
        "final": lambda c: final_bug.draw(c, final),
    }
    for name, draw in shots.items():
        canvas = PreviewCanvas()
        draw(canvas)
        path = os.path.join(OUT, f"{name}.png")
        Image.fromarray(canvas.pixels).save(path)
        print("wrote", os.path.relpath(path))


if __name__ == "__main__":
    main()
