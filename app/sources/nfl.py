"""NFL source -- ESPN's public scoreboard.

seasontype: 1=preseason, 2=regular, 3=post. Note that seasontype alone is ignored
unless dates/week accompany it -- a bare query always returns the current week.
Verified against 2026 preseason: ESPN carries full play-by-play, down/distance and
player box scores for preseason exactly as it does for the regular season.
"""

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
    events = data.get("events") or []
    season = data.get("season") or (events[0].get("season") if events
                                    and isinstance(events[0], dict) else None) or {}
    year = to_int(season.get("year"), 0)
    stype = to_int(season.get("type"), 0)
    week = to_int((data.get("week") or {}).get("number"), 0)
    if not (year and stype in (1, 2, 3) and week):
        return None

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


class NFLSource(Source):
    sport = "nfl"
    poll_interval = 12.0

    def __init__(self, seasontype: int | None = None, year: int | None = None, week: int | None = None):
        self.seasontype = seasontype
        self.year = year
        self.week = week
        self._session = requests.Session()

    def fetch(self) -> list[Game]:
        params = {}
        # ESPN honors seasontype only when a year/week anchors it.
        if self.seasontype and self.year:
            params = {"dates": self.year, "seasontype": self.seasontype}
            if self.week:
                params["week"] = self.week

        try:
            data = get_json(self._session, SCOREBOARD, params)
        except (requests.RequestException, ValueError):
            self._polled(False)
            raise
        self._polled(True)
        return parse_each(data.get("events"), self._parse)

    def previous_week(self) -> list[Game]:
        """Last week's games: the week before whatever ESPN calls current.

        The bare scoreboard says which week and season it's showing; asking
        for that week minus one gets last Sunday's results. Week 1 of a
        season has no week before it in the same season type, so that's empty
        rather than a guess at last season -- except that ESPN's calendar is
        followed across season types, so Wild Card weekend recaps week 18.
        """
        return parse_each(_week_before(self._session, SCOREBOARD, {}), self._parse)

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
