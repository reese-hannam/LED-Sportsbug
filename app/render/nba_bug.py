"""NBA score bug, 128x64.

    x0                            x83 | x84            x127
    +---------------------------------+-----------------+
    |  | UTAH                     112 |       4TH       |
    |    ooooooo                      |                 |  timeout pips
    |  | GS                       108 |      0:42       |
    |    ooooo__                      |                 |
    +---------------------------------+-----------------+
    | S. Curry makes 3PT                                |
    +---------------------------------------------------+

Same shape as the NFL bug, moved to fit basketball's numbers. Scores run to
three digits and abbreviations to four (UTAH), and with a logo in front the
two of them do not fit in the football bug's 72px score column -- "UTAH" ends
at x48 and a right-anchored "112" started at x49. So the divider sits further
right (x84, not x78): the clock column only ever holds "4TH", "2OT", "HALF",
"END 3" and a clock, which need about 35px of its 43.

The bottom strip carries the last play while the game is on (ESPN's text,
shortened -- see _short_play), and the two records when there is no play to
show, e.g. at half-time. Timeouts would be pips under the name like the NFL's,
but ESPN's basketball scoreboard has not been seen to send them; they are
drawn only if it does.
"""

import datetime
import re

from ..matrix import font, text_width
from ..sources.base import FINAL, PRE
from . import logos, widgets as w

SPLIT = 84
SCORE_RIGHT = SPLIT - 3
COL_CX = 106        # centre of the period/clock column
ROW_A_BASE = 17     # baseline of the away abbreviation
ROW_H_BASE = 41     # baseline of the home abbreviation
PIP_DROP = 4        # pips sit this far below the abbreviation baseline
PIP_GAP = 4
NBA_TIMEOUTS = 7    # a team's full allotment per game
LOGO_X = 1
NAME_X = 20         # abbreviation x with a logo in front
NAME_GAP = 4        # clear space between the name and the score/record
STRIP_Y = 49


def _fmt_start(iso: str) -> tuple[str, str]:
    """(day, time) for an upcoming game, e.g. ("TUE", "7:00") -- see nfl_bug."""
    try:
        dt = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%a").upper(), dt.strftime("%-I:%M")
    except Exception:
        return "", ""


def _fit(text: str, f, width: int) -> str:
    while text and text_width(f, text) > width:
        text = text[:-1]
    return text


# ESPN's play text is written for a web page: "Stephen Curry makes 26-foot
# three point jumper (Draymond Green assists)". At 5x7 the strip holds about
# 25 characters, so the assist goes, the first name becomes an initial and the
# long phrases their box-score short forms ("3PT", "FT 2/2") -- which keeps
# who and what, the part worth reading, instead of trimming mid-shot.
_SHORTER = (
    (re.compile(r"\s*\([^)]*\)"), ""),
    # Distance goes first: "26-foot" is the least useful word in the line.
    (re.compile(r"\b\d+-foot\s+", re.I), ""),
    (re.compile(r"\bthree point (jumper|jump shot|shot|pullup jump shot)\b", re.I), "3PT"),
    (re.compile(r"\bthree point\b", re.I), "3PT"),
    (re.compile(r"\bfree throw (\d+) of (\d+)\b", re.I), r"FT \1/\2"),
    (re.compile(r"\bfree throw\b", re.I), "FT"),
    (re.compile(r"\bdefensive rebound\b", re.I), "def reb"),
    (re.compile(r"\boffensive rebound\b", re.I), "off reb"),
    (re.compile(r"\s+"), " "),
)


def _short_play(text: str) -> str:
    s = str(text or "").strip()
    for pattern, repl in _SHORTER:
        s = pattern.sub(repl, s)
    # "Stephen Curry ..." -> "S. Curry ...". Only when the line starts with
    # two capitalised words, so "Timeout" or "End of the 1st Quarter" pass
    # through untouched.
    m = re.match(r"([A-Z])[A-Za-z'.]+ ([A-Z][\w'.-]+)( .*)?$", s)
    if m and m.group(3):
        s = f"{m.group(1)}. {m.group(2)}{m.group(3)}"
    return s.strip()


def _timeout_pips(canvas, x, y, left):
    """Filled = timeout in hand, hollow = used. `left` None = unknown: nothing."""
    if left is None:
        return
    try:
        left = max(0, min(NBA_TIMEOUTS, int(left)))
    except (TypeError, ValueError, OverflowError):
        return
    for i in range(NBA_TIMEOUTS):
        on = i < left
        w.dot(canvas, x + i * PIP_GAP, y, w.YELLOW if on else (55, 55, 55), filled=on)


def _strip(canvas, f, left: str, right: str = "", tint=w.WHITE):
    """The bottom strip: a rule, then one line of 5x7 split left and right."""
    if not (left or right):
        return
    w.hline(canvas, 0, 127, STRIP_Y, (60, 60, 60))
    room = 122
    if right:
        w.text_right(canvas, f, 125, STRIP_Y + 11, w.MUTED, right)
        room -= text_width(f, right) + 6
    if left:
        w.text(canvas, f, 3, STRIP_Y + 11, tint, w.fit_words(f, left, room))


def draw(canvas, game):
    f_abbrev = font("7x13B")
    f_score = font("9x15B")
    f_small = font("5x7")
    f_clock = font("6x10")
    f_record = font("6x10")

    d = game.detail or {}
    live = game.state not in (PRE, FINAL)

    rows = (
        ("away", game.away, ROW_A_BASE, d.get("timeouts_away")),
        ("home", game.home, ROW_H_BASE, d.get("timeouts_home")),
    )

    for side, team, base_y, touts in rows:
        # Logo with the abbreviation kept beside it -- see nfl_bug for why the
        # name stays even when the artwork is there.
        drawn = logos.draw_team(canvas, game, side, LOGO_X, base_y - 14)
        if not drawn:
            w.rect(canvas, 1, base_y - 11, 3, 13, team.color, fill=True)
        name_x = NAME_X if drawn else 8

        # Pre-game the right-hand slot holds the record, otherwise the score.
        if game.state == PRE:
            right, right_f = (team.record or ""), f_record
        else:
            right, right_f = str(team.score), f_score

        # Measured, like cfb_bug: the name gets whatever the score leaves, so
        # "UTAH" next to "112" can never be drawn through it.
        budget = SCORE_RIGHT - text_width(right_f, right) - NAME_GAP - name_x
        name = _fit((team.abbrev or "")[:4], f_abbrev, budget)
        w.text(canvas, f_abbrev, name_x, base_y, w.WHITE, name)

        if right:
            # Record on the name's baseline (see nfl_bug: raised, it read as a
            # superscript); score on the same baseline in the bigger face.
            w.text_right(canvas, right_f, SCORE_RIGHT, base_y,
                         w.MUTED if game.state == PRE else w.WHITE, right)

        if live:
            _timeout_pips(canvas, name_x + 1, base_y + PIP_DROP, touts)

    w.vline(canvas, SPLIT, 2, STRIP_Y - 2, (40, 40, 40))

    if game.state == PRE:
        day, at = _fmt_start(game.start_utc)
        w.text_center(canvas, f_small, COL_CX, 22, w.YELLOW, day)
        w.text_center(canvas, f_small, COL_CX, 34, w.WHITE, at)
        # The line, when there is one -- it's the main thing a pre-game
        # screen can add to who and when. "O/U" spelled out on the right so a
        # bare 217.5 isn't mistaken for anything else.
        spread = str(d.get("spread") or "")
        ou = str(d.get("over_under") or "")
        _strip(canvas, f_small, spread, f"O/U {ou}" if ou else "", w.YELLOW)
        return

    if game.state == FINAL:
        w.text_center(canvas, f_abbrev, COL_CX, 30, w.YELLOW, game.period or "F")
        _strip(canvas, f_small, _records(game), tint=w.MUTED)
        return

    # Period over clock, the clock in 6x10 rather than football's 5x7: in a
    # basketball game the last two minutes ARE the game, and the clock is the
    # thing being watched. Shown exactly as the feed reports it -- it is not
    # ticked locally (see README). At half-time and between quarters the feed
    # holds it at 0.0, so the label says so and the clock is left off.
    period = game.period or ""
    break_ = d.get("halftime") or period == "HALF" or period.startswith("END")
    w.text_center(canvas, f_abbrev, COL_CX, 20 if not break_ else 30, w.YELLOW, period)
    if not break_:
        w.text_center(canvas, f_clock, COL_CX, 38, w.WHITE, str(d.get("clock") or ""))

    play = _short_play(d.get("last_play")) if not break_ else ""
    _strip(canvas, f_small, play or _records(game), tint=w.WHITE if play else w.MUTED)


def _records(game) -> str:
    """'UTAH 9-14  GS 12-11', or '' when the feed has no records."""
    parts = [f"{t.abbrev} {t.record}" for t in (game.away, game.home) if t.record]
    return "  ".join(parts)
