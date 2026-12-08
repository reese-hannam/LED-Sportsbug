"""NBA source -- ESPN's public scoreboard.

Same ESPN shape as football, so the lifecycle (_state, including the
postponed-is-not-final rule) matches the football sources. What differs is
the calendar: basketball plays most nights, so "today" is a date rather than a
week, and the recap of "last time" is yesterday's slate, as it is for MLB.

Verified against the live endpoint in December 2026 (pre-game and finals,
including an OT final: status period 5, detail "Final/OT"). ESPN rejects a
date RANGE for this league ("dates=20261207-20261208" is a 400), so the
small-hours slate below is two single-day requests rather than one ranged one.
"""

import datetime

import requests

from .base import (Game, Team, Source, PRE, LIVE, FINAL, parse_odds, get_json, parse_each,
                   to_int)
from .colors import team_color

# Until 6 AM a late West Coast game still belongs to "tonight".
DAY_ROLLOVER_HOUR = 6


def baseball_day(now: datetime.datetime | None = None) -> datetime.date:
    """The LOCAL date whose slate is "today's" (named for the MLB source,
    which uses the same rollover on the commercial branch)."""
    now = now or datetime.datetime.now()
    if now.hour < DAY_ROLLOVER_HOUR:
        return (now - datetime.timedelta(days=1)).date()
    return now.date()


def _state(status: dict) -> str:
    """Normalized lifecycle from an ESPN `status`. A postponed or cancelled
    game reports "post" with completed=False; calling that FINAL would settle
    every bet on a game that was never played, so it stays PRE."""
    t = status.get("type") or {}
    espn_state = t.get("state", "")
    if espn_state == "post" and t.get("completed") is False:
        return PRE
    return {"in": LIVE, "post": FINAL, "pre": PRE}.get(espn_state, PRE)

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"

QUARTERS = {1: "1ST", 2: "2ND", 3: "3RD", 4: "4TH"}


def _ot(p: int) -> str:
    """'OT' for the first overtime, then '2OT', '3OT' -- how broadcasts say it."""
    n = p - 4
    return "OT" if n <= 1 else f"{n}OT"


def _period(status: dict) -> str:
    """Short period label: '3RD', 'OT', 'HALF', 'END 1', or 'F' / 'F/OT'.

    Half-time and the break after a quarter are called out because the feed's
    clock sits at 0.0 through both, and "2ND 0.0" for fifteen minutes looks
    like the panel froze.
    """
    t = status.get("type") or {}
    p = to_int(status.get("period"), 0)
    if t.get("state") == "post":
        return f"F/{_ot(p)}" if p > 4 else "F"
    if not p:
        return ""
    name = t.get("name") or ""
    if name == "STATUS_HALFTIME":
        return "HALF"
    if name == "STATUS_END_PERIOD":
        return f"END {p}" if p <= 4 else f"END {_ot(p)}"
    return QUARTERS.get(p) or _ot(p)


def _record(c: dict) -> str:
    """The overall record. ESPN lists overall/home/road; overall is normally
    first, but it is picked by type rather than trusted to be."""
    recs = [r for r in c.get("records") or [] if isinstance(r, dict)]
    for r in recs:
        if r.get("type") == "total" or r.get("name") == "overall":
            return str(r.get("summary") or "")
    return str(recs[0].get("summary") or "") if recs else ""


class NBASource(Source):
    sport = "nba"
    poll_interval = 12.0

    def __init__(self, date: str | None = None):
        # "YYYY-MM-DD", local. Pinning a date makes an old slate replayable.
        self.date = date
        self._session = requests.Session()

    def _day(self, day: datetime.date) -> list:
        data = get_json(self._session, SCOREBOARD, {"dates": day.strftime("%Y%m%d")})
        return data.get("events") or []

    def fetch(self) -> list[Game]:
        try:
            if self.date:
                raw = self._day(datetime.date.fromisoformat(self.date))
            else:
                data = get_json(self._session, SCOREBOARD)
                raw = list(data.get("events") or [])
                # A 10:30 PM Pacific tip is still in the 4th at 1 AM Eastern.
                # Through the small hours ask for yesterday explicitly as well,
                # rather than trusting when ESPN flips its default day -- the
                # same dawn rollover the MLB source uses.
                day = baseball_day()
                if day != datetime.date.today():
                    raw = self._day(day) + raw
        except (requests.RequestException, ValueError):
            self._polled(False)
            raise
        self._polled(True)
        games = parse_each(raw, self._parse)
        # The two small-hours requests can both list the same game.
        return list({g.id: g for g in games}.values())

    def previous_week(self) -> list[Game]:
        """Basketball plays most nights, so "last time" means yesterday's
        slate, as for MLB. Empty on the day after an off night and all summer,
        which is right: there is nothing from yesterday to show.

        "Yesterday" is the local date before the current basketball day, so
        at 1 AM it is still the night before last -- last night's games are on
        the live slate until dawn.
        """
        day = datetime.date.fromisoformat(self.date) if self.date else baseball_day()
        return parse_each(self._day(day - datetime.timedelta(days=1)), self._parse)

    def _parse(self, e: dict) -> Game:
        comp = e["competitions"][0]
        status = e.get("status") or {}
        state = _state(status)

        competitors = [c for c in comp.get("competitors") or [] if isinstance(c, dict)]
        sides = {c.get("homeAway"): c for c in competitors}
        if "away" not in sides or "home" not in sides:
            # Not a game we can draw -- parse_each skips it.
            raise ValueError("event without both sides")

        def team(side: str) -> Team:
            c = sides[side]
            t = c.get("team") or {}
            abbrev = t.get("abbreviation") or "TBD"
            return Team(
                abbrev=abbrev,
                score=to_int(c.get("score"), 0),
                color=team_color("nba", abbrev),
                name=t.get("name") or t.get("shortDisplayName") or "",
                record=_record(c),
            )

        # 'situation' exists only while a game is in progress, and for
        # basketball it is thin -- lastPlay is the field ESPN reliably sends.
        sit = comp.get("situation") or {}
        if not isinstance(sit, dict):
            sit = {}

        # Timeouts are read if ESPN sends them, but they were not present in
        # any payload seen while writing this. Missing must stay None
        # ("unknown"), never 0 ("none left"), so the renderer draws nothing.
        def timeouts(key: str):
            value = sit.get(key)
            return to_int(value, None) if isinstance(value, (int, float)) else None

        last_play = sit.get("lastPlay") or {}
        last_play = str(last_play.get("text") or "") if isinstance(last_play, dict) else ""

        period_num = to_int(status.get("period"), 0)
        spread, over_under = parse_odds(comp)

        return Game(
            id=str(e["id"]),
            sport="nba",
            away=team("away"),
            home=team("home"),
            state=state,
            period=_period(status),
            status_detail=(status.get("type") or {}).get("detail", ""),
            start_utc=e.get("date", ""),
            detail={
                # The clock only means something while the game is on; a
                # final reports the length of its last period ("5:00").
                "clock": str(status.get("displayClock") or "") if state == LIVE else "",
                # Raw quarter number: 0 before tip, 5+ in overtime. The alert
                # logic keys "crunch time" off this rather than the label.
                "period_num": period_num,
                "halftime": (status.get("type") or {}).get("name") == "STATUS_HALFTIME",
                "last_play": last_play,
                "timeouts_away": timeouts("awayTimeouts"),
                "timeouts_home": timeouts("homeTimeouts"),
                # Pre-game betting line, drawn on the preview screen.
                "spread": spread,
                "over_under": over_under,
            },
        )
