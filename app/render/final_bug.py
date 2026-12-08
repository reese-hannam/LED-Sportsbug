"""Finished games, 128x64.

The live bugs keep their shape after the final whistle, and that shape is
built around things a final no longer has: the clock column holds a lone "F",
and the down-and-distance strip along the bottom goes black. Most of the
panel ended up spent on nothing -- and with last week's scores in the
rotation, finals are a good share of what the panel shows.

So a final gets the matchup card's composition: logos facing each other, the
score between them with the winner lit and the loser dimmed, names under the
logos, and a footer that says it's over and when it was played.
"""

import datetime

from ..matrix import font
from . import bigtext, logos, widgets as w

BIG_LOGO = 28
LEFT_CX, RIGHT_CX = 20, 108
FOOTER = (48, 48, 54)
# The loser, dimmed far enough to read as "not this one" at a glance --
# MUTED alone was too close to white to tell from across a room.
LOST = (105, 105, 110)


def _status(game) -> str:
    """"FINAL", "FINAL/OT", "FINAL/10" -- never the sources' bare "F"."""
    period = (game.period or "F").upper()
    if period.startswith("FINAL"):
        return period
    return "FINAL" + period[1:] if period.startswith("F") else "FINAL"


def _played(game) -> str:
    """"TODAY", or the day and date it was played: "SUN NOV 2"."""
    try:
        dt = datetime.datetime.fromisoformat(game.start_utc.replace("Z", "+00:00")).astimezone()
    except (AttributeError, ValueError, OverflowError):
        return ""   # OverflowError: a year-1 placeholder date has no local time
    if dt.date() == datetime.datetime.now().astimezone().date():
        return "TODAY"
    return dt.strftime("%a %b %-d").upper()


def draw(canvas, game) -> None:
    away, home = game.away, game.home
    winner = None
    # Only compared when both are real numbers: a score the feed hasn't
    # filled in yet is None, and None > 3 raises.
    if (isinstance(away.score, (int, float)) and isinstance(home.score, (int, float))
            and away.score != home.score):
        winner = "away" if away.score > home.score else "home"
    d = game.detail or {}

    for team, side, cx in ((away, "away", LEFT_CX), (home, "home", RIGHT_CX)):
        if not logos.draw_team(canvas, game, side, cx - BIG_LOGO // 2, 2, size=BIG_LOGO):
            # No artwork: a block of the team colour keeps the composition.
            w.rect(canvas, cx - 9, 5, 18, 22, team.color, fill=True)
        lit = winner in (None, side)
        # Fitted rather than set in one font: 7x13B turns M into H, and a
        # final is exactly where "MICH 28" has to read right.
        bigtext.fill(canvas, (team.abbrev or "")[:5], (cx - 19, 32, 38, 13),
                     w.WHITE if lit else LOST, scales=(1,))

    # The score between the logos, the winner's number bright and the
    # loser's dimmed: who won reads from across the room without the names.
    # Basketball scores run to three digits, and three 10x20 digits are 28px:
    # two of them overlap each other and the logos. A smaller face, pushed
    # out toward the logos, keeps a clear gap either side of the dash.
    # Both scores share one size, so a 99-101 final doesn't look lopsided.
    wide = any(len(str(t.score)) > 2 for t in (away, home))
    score_font, centres = ("7x13B", (48, 80)) if wide else ("10x20", (50, 78))
    for team, side, cx in ((away, "away", centres[0]), (home, "home", centres[1])):
        rgb = w.WHITE if winner in (None, side) else LOST
        bigtext.draw_centered(canvas, score_font, str(team.score), cx, 16, rgb)
        # A ranking sits under its team's score, in the gap between the names.
        rank = d.get(f"rank_{side}")
        if rank:
            w.text_center(canvas, font("5x7"), cx, 42, w.YELLOW, f"#{rank}")
    w.rect(canvas, 62, 16, 4, 2, w.MUTED, fill=True)

    w.hline(canvas, 0, 127, 49, FOOTER)
    f_small = font("5x7")
    w.text(canvas, f_small, 3, 60, w.YELLOW, _status(game))
    played = _played(game)
    if played:
        w.text_right(canvas, f_small, 125, 60, w.MUTED, played)
