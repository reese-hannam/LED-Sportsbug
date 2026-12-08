"""Turn a stream of game snapshots into discrete events.

The sources hand back whole-game state on every poll, not a change feed, so
anything event-shaped -- a score, later a turnover or a big play -- has to be
found by diffing consecutive snapshots.

Two rules matter here:
  * A game seen for the first time is seeded SILENTLY. Otherwise every restart
    mid-game would fire an alert for a touchdown that happened an hour ago.
  * Every event carries a stable `key`, so the same score can't alert twice when
    a poll returns identical data or an API briefly flaps a value back and forth.
"""

from dataclasses import dataclass, field

from .sources.base import Game, Team, trim_oldest
from .sources.playtext import summarize_scoring, describe_score

SCORE = "score"

# Where a scoring alert sits against the fantasy and bet alerts, when one play
# fires several. Lower goes first.
#
# The game's own score LEADS its play. A touchdown is the cause; your fantasy
# quarterback throwing it and your parlay leg landing are consequences, and
# reading the consequence first ("S.SANDERS 8-YARD TD PASS", then "CLE
# TOUCHDOWN") makes the second alert look like a second score. These used to be
# tuned per domain in isolation -- fantasy touchdowns were 6 against a score's
# 10 -- which put them in exactly the wrong order.
#
# The one thing still louder is a completed parlay (priority 1), which is rare
# enough and final enough to be worth leading with.
SCORE_PRIORITY = 2          # touchdown-sized
SCORE_PRIORITY_MINOR = 3    # field goal, extra point, a run in

# Points scored -> what to call it. NFL reports the PAT as its own +1 play, so a
# touchdown usually arrives as 6 then 1 rather than 7.
NFL_LABELS = {1: "EXTRA POINT", 2: "SAFETY", 3: "FIELD GOAL", 6: "TOUCHDOWN",
              7: "TOUCHDOWN", 8: "TOUCHDOWN"}

# Memory ceilings for a detector that lives for months. A day's MLB slate plus
# a CFB Saturday is ~120 games, and a game's scores are a few dozen keys; these
# keep weeks of headroom while still bounding a season. Oldest go first --
# games long over.
MAX_GAMES = 1000
MAX_KEYS = 5000


@dataclass
class Event:
    kind: str
    game_id: str
    sport: str
    # The team that scored, and who they're playing.
    team: Team
    opponent: Team
    points: int
    label: str
    # Full context so the renderer can draw a scoreboard without a second lookup.
    away: Team
    home: Team
    period: str
    key: str
    # Game clock when it happened, and what actually happened. Both are what make
    # the alert tell you something the score line doesn't.
    clock: str = ""
    description: str = ""
    # The same thing split into two short lines that fit the panel without
    # scrolling: who scored, and how.
    scorer: str = ""
    how: str = ""
    # MLB only: who came around to score on the play.
    scored: str = ""
    priority: int = 50
    detail: dict = field(default_factory=dict)


def score_label(sport: str, points: int, play_text: str = "") -> str:
    if sport in ("nfl", "cfb"):
        if points == 2 and play_text:
            # +2 on its own is a safety OR a two-point try that reached the
            # scoreboard a poll after its touchdown -- and the try is several
            # times more common. ESPN folds the try into the touchdown's play
            # text ("TWO-POINT CONVERSION ATTEMPT ... SUCCEEDS"), so the text
            # tells them apart; without any text it stays "SAFETY" as before.
            text = play_text.lower()
            if "safety" not in text and ("two-point" in text or "two point" in text):
                return "2PT CONVERSION"
        return NFL_LABELS.get(points, "SCORE")
    if points == 1:
        return "RUN"
    return f"{points} RUNS"


class EventDetector:
    """Diffs successive game lists and yields events worth showing."""

    def __init__(self):
        # (sport, game_id) -> (away_score, home_score). Keyed by sport as well
        # as id because one detector now sees every active sport, and MLB game
        # ids and ESPN event ids come from unrelated numbering schemes -- they
        # don't overlap today, but nothing guarantees they won't.
        self._scores: dict[tuple[str, str], tuple[int, int]] = {}
        # Used as an insertion-ordered set, so the oldest can be dropped.
        self._seen_keys: dict[str, None] = {}

    def reset(self) -> None:
        """Called when the source changes -- old scores mean nothing now."""
        self._scores.clear()
        self._seen_keys.clear()

    def detect(self, games: list[Game]) -> list[Event]:
        events: list[Event] = []

        for g in games:
            current = (g.away.score, g.home.score)
            ident = (g.sport, g.id)
            previous = self._scores.get(ident)
            self._scores[ident] = current

            # First sighting: record the score, say nothing.
            if previous is None:
                continue
            if current == previous:
                continue

            if g.sport == "nba":
                events.extend(self._nba_lead_change(g, previous, current))
                continue

            last_play = g.detail.get("last_play", "")
            scorer, how = describe_score(last_play)

            for side, prev, now in (
                ("away", previous[0], current[0]),
                ("home", previous[1], current[1]),
            ):
                delta = now - prev
                # Negative deltas are stat corrections, not scores.
                if delta <= 0:
                    continue

                team = g.away if side == "away" else g.home
                opponent = g.home if side == "away" else g.away
                key = f"{g.sport}:{g.id}:{side}:{now}"
                if key in self._seen_keys:
                    continue
                self._seen_keys[key] = None

                events.append(Event(
                    kind=SCORE,
                    game_id=g.id,
                    sport=g.sport,
                    team=team,
                    opponent=opponent,
                    points=delta,
                    label=score_label(g.sport, delta, last_play),
                    away=g.away,
                    home=g.home,
                    period=g.period,
                    key=key,
                    clock=g.detail.get("clock", ""),
                    description=summarize_scoring(last_play),
                    scorer=scorer,
                    how=how,
                    priority=SCORE_PRIORITY if delta >= 6 else SCORE_PRIORITY_MINOR,
                    detail=dict(g.detail),
                ))

        trim_oldest(self._scores, MAX_GAMES)
        trim_oldest(self._seen_keys, MAX_KEYS)
        return events

    def _nba_lead_change(self, g: Game, previous: tuple, current: tuple) -> list[Event]:
        """Basketball doesn't alert per basket: there's one every 20 seconds,
        and a favourite's game would never let the panel show anything else.

        What's worth interrupting for is a team TAKING the lead in crunch time
        -- the 4th quarter or overtime. A tie doesn't fire (nobody leads), and
        going from a tie back to the same team that led before still counts,
        because the other side had just pulled level.
        """
        if to_period(g) < 4:
            return []

        def leader(score):
            return (score[0] > score[1]) - (score[0] < score[1])   # 1 away, -1 home, 0 tied

        before, now = leader(previous), leader(current)
        if now == 0 or now == before:
            return []
        side = "away" if now > 0 else "home"
        team = g.away if side == "away" else g.home
        opponent = g.home if side == "away" else g.away
        key = f"nba:{g.id}:lead:{current[0]}-{current[1]}"
        if key in self._seen_keys:
            return []
        self._seen_keys[key] = None
        margin = abs(current[0] - current[1])
        points = max(0, (current[0] - previous[0]) if side == "away" else (current[1] - previous[1]))
        return [Event(
            kind=SCORE,
            game_id=g.id,
            sport=g.sport,
            team=team,
            opponent=opponent,
            points=points,
            label="TAKES LEAD",
            away=g.away,
            home=g.home,
            period=g.period,
            key=key,
            clock=g.detail.get("clock", ""),
            scorer=(team.name or team.abbrev).upper(),
            how=f"UP {margin}",
            priority=SCORE_PRIORITY,
            detail=dict(g.detail),
        )]


def to_period(g: Game) -> int:
    """The quarter number of a basketball game: 5+ is overtime, 0 before tip."""
    try:
        return int(g.detail.get("period_num") or 0)
    except (TypeError, ValueError):
        return 0
