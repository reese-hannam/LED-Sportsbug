"""NFL source -- ESPN's public scoreboard.

seasontype: 1=preseason, 2=regular, 3=post. Note that seasontype alone is ignored
unless dates/week accompany it -- a bare query always returns the current week.
Verified against 2026 preseason: ESPN carries full play-by-play, down/distance and
player box scores for preseason exactly as it does for the regular season.
"""

import time
from datetime import datetime, timezone

import requests

from .base import (Game, Team, Source, PRE, LIVE, FINAL, parse_odds, get_json,
                   parse_each, to_int)
from .colors import team_color

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"

PRESEASON, REGULAR, POSTSEASON = 1, 2, 3


def _state(status: dict) -> str:
    """Normalized lifecycle from an ESPN `status`. Shared with college football.

    A postponed or cancelled game reports state "post" with completed=False.
    Calling that FINAL would draw a 0-0 final and -- worse -- settle every
    bet on it (an over BUSTED, an under HIT) for a game that was never played,
    so it stays PRE; its status_detail still says "Postponed".
    """
    t = status.get("type") or {}
    espn_state = t.get("state", "")
    if espn_state == "post" and t.get("completed") is False:
        return PRE
    return {"in": LIVE, "post": FINAL, "pre": PRE}.get(espn_state, PRE)


def _period(status: dict) -> str:
    p = to_int(status.get("period"), 0)
    if (status.get("type") or {}).get("state") == "post":
        return "F/OT" if p > 4 else "F"
    if not p:
        return ""
    return {1: "1ST", 2: "2ND", 3: "3RD", 4: "4TH"}.get(p, f"OT{p - 4}")


def _calendar(data: dict) -> list:
    """ESPN's week order for this season: [(season type, week), ...], with
    the Pro Bowl left out (it is no one's "last week" or "next week")."""
    order = []
    leagues = data.get("leagues") or [{}]
    calendar = (leagues[0] if isinstance(leagues[0], dict) else {}).get("calendar") or []
    for block in calendar:
        if not isinstance(block, dict):
            continue  # some leagues send a bare list of dates instead
        t = to_int(block.get("value"), 0)
        if t not in (1, 2, 3):
            continue
        for entry in block.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            if "pro bowl" in str(entry.get("label", "")).lower():
                continue
            w = to_int(entry.get("value"), 0)
            if w:
                order.append((t, w))
    return order


def _season_week(data: dict):
    """(season year, season type, week) this bare scoreboard is showing."""
    events = data.get("events") or []
    season = data.get("season") or (events[0].get("season") if events
                                    and isinstance(events[0], dict) else None) or {}
    return (to_int(season.get("year"), 0), to_int(season.get("type"), 0),
            to_int((data.get("week") or {}).get("number"), 0))


def _previous_week(data: dict):
    """(season year, season type, week) of the week before the one this bare
    scoreboard shows, or None if there isn't one worth showing.

    Read from ESPN's own calendar (leagues[0].calendar), because "week - 1"
    is wrong at every boundary a customer will hit: Wild Card weekend is
    postseason week 1 (the week before it is regular-season week 18, not
    "week 0"); NFL postseason week 4 is the Pro Bowl in some seasons, which is
    no recap of anything; and college football's playoff is "week 999" after
    the bowls' week 1. The off-season (type 4) and the first week of the
    preseason and of the regular season have no recap. The season YEAR
    is ESPN's, not the calendar's, so January playoffs still ask for last
    year's season.
    """
    year, stype, week = _season_week(data)
    if not (year and stype in (1, 2, 3) and week):
        return None

    order = _calendar(data)
    if (stype, week) in order:
        i = order.index((stype, week))
        if i == 0:
            return None
        prev = order[i - 1]
        # Only the postseason looks back across a season type. Week 1 of the
        # regular season recapping the last preseason week would be "last
        # week" in name only.
        if prev[0] != stype and stype != 3:
            return None
        return (year, *prev)
    # No usable calendar: the old rule, which is right mid-season and merely
    # empty at a boundary.
    return (year, stype, week - 1) if week > 1 else None


def _week_before(session, url, base: dict) -> list:
    """Events from the week before the scoreboard's current one. Shared with
    college football, which uses the same ESPN shape."""
    prev = _previous_week(get_json(session, url, base))
    if prev is None:
        return []
    year, stype, week = prev
    data = get_json(session, url, {**base, "dates": year, "seasontype": stype, "week": week})
    return data.get("events") or []


# Once the week's last game ends, how long its finals stay up before the
# panel moves on to next week. Long enough for the final-score alert, bet
# settlement and a five-minute broadcast delay to all play out first.
ROLL_GRACE_SECONDS = 15 * 60
# While rolled, the finished week can't change, so it's re-read this rarely.
FINISHED_RECHECK_SECONDS = 300


def _next_week(data: dict):
    """(season year, season type, week) of the week after this one, from
    ESPN's calendar, or None at the end of the season (or with no calendar:
    guessing "week + 1" past the last week would fetch nothing useful)."""
    year, stype, week = _season_week(data)
    order = _calendar(data)
    if not (year and (stype, week) in order):
        return None
    i = order.index((stype, week))
    return (year, *order[i + 1]) if i + 1 < len(order) else None


def _week_over(events: list) -> bool:
    """Every game of the week has been played (or called off). A postponed
    game reads "post" too, and must not hold the whole week back."""
    seen = False
    for e in events:
        if not isinstance(e, dict):
            continue
        if ((e.get("status") or {}).get("type") or {}).get("state") != "post":
            return False
        seen = True
    return seen


def _last_kickoff(events: list) -> float:
    latest = 0.0
    for e in events:
        try:
            when = datetime.fromisoformat(str(e.get("date", "")).replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        latest = max(latest, when.timestamp())
    return latest


class WeekRoller:
    """Moves a football scoreboard on to next week as soon as this week is over.

    ESPN's bare scoreboard keeps showing a finished week until its calendar
    week ends -- Wednesday morning for the NFL -- so Monday night's final
    would otherwise sit up for a day and a half before next week's matchups
    appeared. Once every game is over (plus a grace period), this fetches the
    next week from ESPN's calendar instead, and the week that just finished
    becomes "last week" for the recap.

    Shared with college football, which has the same ESPN shape.
    """

    def __init__(self, session, url: str, base: dict):
        self._session, self._url, self._base = session, url, base
        self._over_since: float | None = None
        self._finished: dict | None = None   # the week just played, once rolled
        self._finished_at = 0.0

    @property
    def rolled(self) -> bool:
        return self._finished is not None

    def events(self) -> list:
        now = time.time()
        if self._finished is not None and now - self._finished_at < FINISHED_RECHECK_SECONDS:
            data = self._finished
        else:
            data = get_json(self._session, self._url, self._base)
        events = data.get("events") or []
        if not _week_over(events):
            self._over_since, self._finished = None, None
            return events
        if self._over_since is None:
            # A restart long after the last game shouldn't wait out the grace
            # again: the week is plainly done.
            long_done = now - _last_kickoff(events) > 6 * 3600
            self._over_since = now - (ROLL_GRACE_SECONDS if long_done else 0)
        nxt = _next_week(data)
        if nxt is None or now - self._over_since < ROLL_GRACE_SECONDS:
            return events
        year, stype, week = nxt
        upcoming = get_json(self._session, self._url,
                            {**self._base, "dates": year, "seasontype": stype, "week": week})
        if data is not self._finished:
            self._finished, self._finished_at = data, now
        return upcoming.get("events") or []

    def previous(self) -> list:
        """Last week's events: the week just finished once rolled, otherwise
        the week before the one ESPN calls current."""
        if self._finished is not None:
            return self._finished.get("events") or []
        return _week_before(self._session, self._url, self._base)


class NFLSource(Source):
    sport = "nfl"
    poll_interval = 12.0

    def __init__(self, seasontype: int | None = None, year: int | None = None, week: int | None = None):
        self.seasontype = seasontype
        self.year = year
        self.week = week
        self._session = requests.Session()
        self._weeks = WeekRoller(self._session, SCOREBOARD, {})

    @property
    def rolled(self) -> bool:
        """Showing next week because this one is over -- the poller refreshes
        "last week" when this changes."""
        return self._weeks.rolled

    def fetch(self) -> list[Game]:
        params = {}
        # ESPN honors seasontype only when a year/week anchors it.
        if self.seasontype and self.year:
            params = {"dates": self.year, "seasontype": self.seasontype}
            if self.week:
                params["week"] = self.week

        try:
            events = (get_json(self._session, SCOREBOARD, params).get("events") if params
                      else self._weeks.events())
        except (requests.RequestException, ValueError):
            self._polled(False)
            raise
        self._polled(True)
        return parse_each(events, self._parse)

    def previous_week(self) -> list[Game]:
        """Last week's games: the week before whatever ESPN calls current.

        The bare scoreboard says which week and season it's showing; asking
        for that week minus one gets last Sunday's results. Week 1 of a
        season has no week before it in the same season type, so that's empty
        rather than a guess at last season -- except that ESPN's calendar is
        followed across season types, so Wild Card weekend recaps week 18.
        Once the week is over and the panel has moved on, it is the week that
        just finished.
        """
        return parse_each(self._weeks.previous(), self._parse)

    def _parse(self, e: dict) -> Game:
        comp = e["competitions"][0]
        status = e.get("status") or {}
        state = _state(status)

        competitors = [c for c in comp.get("competitors") or [] if isinstance(c, dict)]
        sides = {c.get("homeAway"): c for c in competitors}

        def team(side: str) -> Team:
            c = sides.get(side) or {}
            t = c.get("team") or {}
            # A playoff slot not yet decided can come with no abbreviation.
            abbrev = t.get("abbreviation") or "TBD"
            recs = c.get("records") or []
            return Team(
                abbrev=abbrev,
                score=to_int(c.get("score"), 0),
                color=team_color("nfl", abbrev),
                name=t.get("name") or "",
                record=(recs[0] or {}).get("summary", "") if recs else "",
            )

        # 'situation' is present only while a game is actually in progress.
        sit = comp.get("situation", {}) or {}
        poss_id = sit.get("possession")
        poss = ""
        for c in competitors:
            if poss_id is not None and str(c.get("id")) == str(poss_id):
                poss = (c.get("team") or {}).get("abbreviation", "")

        # Timeouts live on `situation` and so exist only while a game is in
        # progress. Unverified against a live feed (the 2026 preseason ended
        # before this was written), hence the defensive reads -- a missing field
        # must render as "unknown", never as "zero timeouts left".
        def timeouts(key: str):
            value = sit.get(key)
            return to_int(value, None) if isinstance(value, (int, float)) else None

        spread, over_under = parse_odds(comp)

        return Game(
            id=str(e["id"]),
            sport="nfl",
            away=team("away"),
            home=team("home"),
            state=state,
            period=_period(status),
            status_detail=(status.get("type") or {}).get("detail", ""),
            start_utc=e.get("date", ""),
            detail={
                "clock": status.get("displayClock", ""),
                "down_distance": sit.get("shortDownDistanceText", ""),
                "yardline": sit.get("possessionText", ""),
                "possession": poss,
                "red_zone": bool(sit.get("isRedZone")),
                "last_play": (sit.get("lastPlay") or {}).get("text") or "",
                "timeouts_away": timeouts("awayTimeouts"),
                "timeouts_home": timeouts("homeTimeouts"),
                # Pre-game betting line, drawn on the preview screen.
                "spread": spread,
                "over_under": over_under,
            },
        )
