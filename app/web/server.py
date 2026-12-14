"""Control center — the same web UI that will run on the Pi.

Deliberately dependency-light on the client side: one HTML file, no build step,
polling fetch. It has to be usable from a phone over the Pi's own Wi-Fi.
"""

import os
import threading
import time
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi import Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..bets import Bet, OVER, UNDER, normalize_goal, LEGS_PER_PAGE_CHOICES
from ..config import SPORTS, BET_SPORTS
from ..fantasy import FantasyPlayer, POSITIONS, DEF_PREFIX
from ..fantasy_events import CATEGORIES, MIN_DURATION, MAX_DURATION
from ..bet_events import (CATEGORIES as BET_CATEGORIES, LEG_HIT, PROGRESS)
from ..events import Event, SCORE, score_label
from ..sources.base import Team
from ..tracker import roster as team_roster, curated_roster, stat_catalog
from ..sources.cfb_meta import CONFERENCES as cfb_confs, cfb_teams_by_conference


def cfb_conferences():
    return cfb_confs

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")



# Size limits on everything the page can send. The UI never comes close to
# them; they exist so one bad (or hostile) request can't make the device
# write a huge config.json to its SD card.
_ID = 64        # any id or short key in a path or body
_NAME = 64      # names people type
_SHORT = 16     # sport keys, directions, team abbreviations
_MANY = 200     # lists of ids


class NewBet(BaseModel):
    sport: str = Field(max_length=_SHORT)
    game_id: str = Field(max_length=_ID)
    player_id: str = Field(max_length=_ID)
    player_name: str = Field(max_length=_NAME)
    team: str = Field(max_length=_SHORT)
    stat: str = Field(max_length=_ID)
    direction: str = Field(max_length=_SHORT)
    # The number to reach (over) or not pass (under). Whole numbers; a book
    # line typed out of habit is rounded to the goal it implies -- see
    # bets.normalize_goal. Optional only because a fixed-goal market like
    # anytime TD has nothing to ask.
    goal: float | None = Field(default=None, allow_inf_nan=False, le=100000)
    parlay_id: str | None = Field(default=None, max_length=_ID)


class NewParlay(BaseModel):
    name: str = Field(default="Parlay", max_length=_NAME)
    bet_ids: list[Annotated[str, Field(max_length=_ID)]] = Field(default=[], max_length=_MANY)


class NewFantasyTeam(BaseModel):
    name: str = Field(default="My Team", max_length=_NAME)


class NewFantasyPlayer(BaseModel):
    team_id: str = Field(max_length=_ID)
    athlete_id: str = Field(max_length=_ID)
    name: str = Field(max_length=_NAME)
    position: str = Field(max_length=_SHORT)
    team: str = Field(default="", max_length=_SHORT)


class AlertPrefs(BaseModel):
    styles: dict = Field(default={}, max_length=50)
    durations: dict = Field(default={}, max_length=50)


class ParlayContext(BaseModel):
    enabled: bool | None = None
    page_seconds: float | None = Field(default=None, allow_inf_nan=False)


class ProgressPace(BaseModel):
    pace: str = Field(max_length=16)


class ActiveSports(BaseModel):
    sports: list[Annotated[str, Field(max_length=_SHORT)]] = Field(default=[], max_length=10)


class CFBFilters(BaseModel):
    filters: list[Annotated[str, Field(max_length=_ID)]] = Field(default=[], max_length=_MANY)


class NewCountdown(BaseModel):
    label: str = Field(default="", max_length=_NAME)
    target_iso: str = Field(max_length=40)


class FaceSlot(BaseModel):
    kind: str = Field(max_length=_ID)
    countdown_id: str | None = Field(default=None, max_length=_ID)


class NewFace(BaseModel):
    name: str = Field(default="Face", max_length=_NAME)
    layout: str = Field(max_length=_ID)
    slots: list[FaceSlot] = Field(default=[], max_length=16)


class WeatherLocation(BaseModel):
    location: str = Field(max_length=100)


class WifiCredentials(BaseModel):
    # 32 bytes is the most an SSID can be; 63 characters (or 64 hex digits)
    # the most a WPA password can be.
    ssid: str = Field(max_length=32)
    password: str | None = Field(default=None, max_length=64)


class WallOrder(BaseModel):
    ids: list[Annotated[str, Field(max_length=_ID)]] = Field(default=[], max_length=_MANY)


class WallPreview(BaseModel):
    face: dict
    # Also put it on the panel for a little while, so it can be judged on
    # the wall rather than on a phone screen.
    panel: bool = False


class Settings(BaseModel):
    show_logos: dict | None = Field(default=None, max_length=10)
    favorites_only: dict | None = Field(default=None, max_length=10)
    schedule_look: str | None = Field(default=None, max_length=_ID)
    rotate_seconds: float | None = Field(default=None, allow_inf_nan=False)
    brightness: int | None = None
    include_finished: bool | None = None
    schedule_with_live: dict | None = Field(default=None, max_length=10)
    recap: dict | None = Field(default=None, max_length=10)
    bets_in_rotation: bool | None = None
    parlay_legs_per_page: int | None = None
    nfl_seasontype: int | None = Field(default=None, ge=1, le=4)
    # 0 means "the current one" -- see the refetch loop at the end.
    nfl_year: int | None = Field(default=None, ge=0, le=2100)
    nfl_week: int | None = Field(default=None, ge=0, le=30)
    replay_speed: float | None = Field(default=None, allow_inf_nan=False)
    alerts_enabled: bool | None = None
    alert_seconds: float | None = Field(default=None, allow_inf_nan=False)
    broadcast_delay: float | None = Field(default=None, allow_inf_nan=False)
    mlb_date: str | None = Field(default=None, max_length=10)
    lifestyle_mode: bool | None = None
    lifestyle_alerts: bool | None = None
    clock_enabled: bool | None = None
    clock_style: str | None = Field(default=None, max_length=_ID)
    clock_seconds: bool | None = None
    clock_show_date: bool | None = None
    clock_analog_digital: bool | None = None
    lifestyle_colors: dict | None = Field(default=None, max_length=20)
    lifestyle_scale: dict | None = Field(default=None, max_length=20)
    weather_enabled: bool | None = None
    weather_show_time: bool | None = None
    weather_show_conditions: bool | None = None
    weather_show_hilo: bool | None = None
    weather_show_sun: bool | None = None
    weather_units: str | None = Field(default=None, max_length=_SHORT)
    message_enabled: bool | None = None
    message_text: str | None = Field(default=None, max_length=1000)
    wall_rotate_seconds: float | None = Field(default=None, allow_inf_nan=False)


# How many of each thing one device keeps. Far past what anyone sets up, and
# small enough that the config stays a quick write on the SD card.
MAX_BETS = 200
MAX_FANTASY_TEAMS = 20
MAX_FANTASY_PLAYERS = 300
MAX_COUNTDOWNS = 50
MAX_FACES = 60
MAX_FAVORITES = 200
MAX_BODY_BYTES = 256 * 1024


def create_app(state, display, queue) -> FastAPI:
    """`display` carries live render info the state doesn't own (current game)."""
    app = FastAPI(title="LED Sports Bug", docs_url=None, redoc_url=None)
    from starlette.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    # First-time setup, updates, time zone, restart/reset, and the redirect
    # that makes the setup page pop up on a phone joined to the hotspot.
    from .device import register as register_device
    register_device(app, state, display)

    # Errors the page can show as they are: one plain sentence in `detail`.
    # FastAPI's own 422 carries a list there, which the page can only turn
    # into "That didn't work (422)".
    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        errs = exc.errors()
        first = errs[0] if errs else {}
        field = next((str(x) for x in reversed(first.get("loc") or ()) if isinstance(x, str)
                      and x not in ("body", "query", "path")), "")
        msg = str(first.get("msg") or "invalid request")
        return JSONResponse({"detail": f"{field}: {msg}" if field else msg}, status_code=422)

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception):
        return JSONResponse({"detail": "Something went wrong on the SportsBug. Try again."},
                            status_code=500)

    # The page, its script and the state it polls are text, and shrink about
    # 4x. Level 5 keeps the Pi's CPU cost near nothing for that saving.
    from starlette.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

    @app.middleware("http")
    async def body_limit(request: Request, call_next):
        # Nothing the page sends is more than a few KB.
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if size > MAX_BODY_BYTES:
            return JSONResponse({"detail": "That request is too large."}, status_code=413)
        return await call_next(request)

    @app.get("/manifest.json")
    def manifest():
        """What "Add to Home Screen" reads: name, icons, and to open
        full-screen like an app rather than as a browser tab."""
        return FileResponse(os.path.join(STATIC, "manifest.json"),
                            media_type="application/manifest+json")

    @app.get("/")
    def index():
        """The page, never cached, with its script and styles stamped by file
        time -- a phone that loaded v1 last week must not keep running it."""
        from fastapi.responses import HTMLResponse
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
            html = f.read()
        for name in ("app.js", "setup.js", "app.css"):
            stamp = int(os.path.getmtime(os.path.join(STATIC, name)))
            html = html.replace(f"/static/{name}", f"/static/{name}?v={stamp}")
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/tv")
    def tv():
        """Fullscreen view of the panel, for a laptop or tablet.

        A viewer, not a second renderer: it consumes the frames the emulator
        already broadcasts, so it costs the render loop nothing.
        """
        return FileResponse(os.path.join(STATIC, "tv.html"))

    @app.get("/api/state")
    def get_state():
        # The app reaching the panel over its new network means whoever just
        # joined it from the setup page has found it again: the panel can stop
        # showing CONNECTED / NOW OPEN and get on with scores.
        net = state.network or {}
        if net.get("just_joined") and not net.get("hotspot"):
            from .. import wifi
            wifi.found()
            state.set_network({**net, "just_joined": None})   # now, not at the next poll
        return state.snapshot(
            now_showing=display.get("current_id"),
            alert_info=display.get("alert"),
            now_screen=display.get("current_screen"),
        )

    @app.post("/api/favorite/{sport}/{abbrev}")
    def favorite(sport: str, abbrev: str):
        if sport not in SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        if not abbrev.strip() or len(abbrev) > _SHORT:
            raise HTTPException(400, "that isn't a team")
        favs = state.favorites.get(sport) or []
        if abbrev.upper() not in favs and len(favs) >= MAX_FAVORITES:
            raise HTTPException(409, f"That's the most favorites a sport can have ({MAX_FAVORITES}).")
        on = state.toggle_favorite(sport, abbrev)
        return {"ok": True, "favorite": on, "favorites": state.favorites[sport]}

    @app.post("/api/favorites/{sport}/clear")
    def clear_favorites(sport: str):
        if sport not in SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        state.favorites[sport] = []
        state.persist()
        return {"ok": True, "favorites": []}

    @app.post("/api/alert/test")
    def test_alert(game_id: str | None = None):
        """Fire a synthetic alert so the popup can be checked without waiting.

        Deliberately bypasses broadcast_delay -- this is an explicit on-demand
        check, not a real event that could spoil anything.
        """
        games = state.games
        game = next((g for g in games if g.id == game_id), None) if game_id else None
        if game is None:
            game = next((g for g in games if state.is_favorite_game(g)), None)
        if game is None:
            game = games[0] if games else None
        if game is None:
            raise HTTPException(409, "no games loaded to build a test alert from")

        # College football scores like the NFL, so a test alert there should
        # read TOUCHDOWN, not the 1-point EXTRA POINT that baseball's "1 run" maps to.
        points = 7 if game.sport in ("nfl", "cfb") else 3 if game.sport == "nba" else 1
        queue.push(Event(
            kind=SCORE,
            game_id=game.id,
            sport=game.sport,
            team=game.home,
            opponent=game.away,
            points=points,
            label=score_label(game.sport, points),
            away=game.away,
            home=Team(game.home.abbrev, game.home.score + points,
                      game.home.color, game.home.name, game.home.record),
            period=game.period,
            key=f"test:{time.time()}",
            priority=5,
        ))
        return {"ok": True, "game": game.matchup}

    @app.post("/api/alert/dismiss")
    def dismiss_alert():
        queue.clear()
        return {"ok": True}

    # -- demo ---------------------------------------------------------------

    @app.post("/api/demo/start")
    def demo_start():
        """Take the panel through every feature, for filming or a first look.

        Everything it changes is restored when it finishes or is stopped, and
        nothing it does is written to config.json.
        """
        from .. import demo
        if not demo.start(state, queue):
            raise HTTPException(409, "the demo is already running")
        return {"ok": True, "seconds": round(demo.seconds())}

    @app.post("/api/demo/stop")
    def demo_stop():
        from .. import demo
        demo.stop()
        return {"ok": True}

    # -- bets ---------------------------------------------------------------

    @app.get("/api/bets/catalog")
    def bets_catalog(sport: str):
        """Stat types available for a sport, for the picker's stat dropdown."""
        if sport not in BET_SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        return {"stats": stat_catalog(sport)}

    @app.get("/api/bets/roster")
    def bets_roster(sport: str, team: str, full: bool = False):
        """Team roster, so a prop can be entered before the game starts.

        Defaults to the curated common-bets list (NFL only); pass full=true
        for the "someone made an unusual bet" escape hatch to the whole roster.
        """
        if sport not in BET_SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        if not team.strip() or len(team) > _SHORT:
            raise HTTPException(400, "pick a team")
        if not full:
            curated = curated_roster(sport, team)
            if curated:
                return {"players": curated, "curated": True}
        return {"players": team_roster(sport, team), "curated": False}

    @app.post("/api/bets")
    def add_bet(b: NewBet):
        if b.direction not in (OVER, UNDER):
            raise HTTPException(400, "direction must be 'over' or 'under'")
        if b.sport not in BET_SPORTS:
            raise HTTPException(400, f"unknown sport: {b.sport}")

        catalog = {s["key"]: s for s in stat_catalog(b.sport)}
        if b.stat not in catalog:
            raise HTTPException(400, f"unknown stat for {b.sport}: {b.stat}")
        market = catalog[b.stat]

        direction = b.direction
        if market.get("fixed_goal") is not None:
            # Anytime TD asks exactly one question -- at least one? -- so the
            # goal and direction aren't the form's to set. Anything sent is
            # ignored rather than rejected, so a stale form can't fail.
            goal = float(market["fixed_goal"])
            direction = OVER
        else:
            if b.goal is None:
                raise HTTPException(400, "enter a goal, e.g. 80 for 80+ yards")
            goal = normalize_goal(direction, b.goal)
            if goal < 0:
                raise HTTPException(400, "a goal can't be negative")
            if direction == OVER and goal < 1:
                raise HTTPException(400, "an over needs a goal of at least 1")
        if len(state.bets.bets) >= MAX_BETS:
            raise HTTPException(409, f"That's the most bets the SportsBug can track ({MAX_BETS}). "
                                     "Delete some old ones first.")
        if b.parlay_id and not any(p.id == b.parlay_id for p in state.bets.parlays):
            raise HTTPException(404, "that parlay no longer exists")
        if not b.game_id or not b.player_id or not b.player_name.strip():
            raise HTTPException(400, "pick a game and a player")

        bet = state.bets.add(Bet(
            sport=b.sport,
            game_id=b.game_id,
            player_id=str(b.player_id),
            # 32, not 16: the old cut stored "CHRISTIAN MCCAFF", which every
            # renderer then abbreviated to "C.MCCAFF". Renderers fit names to
            # the space they have; storage shouldn't pre-empt that.
            # Stored as spelled ("CeeDee", "McCaffrey"); the panel capitalizes.
            player_name=b.player_name.strip()[:32],
            team=b.team.upper(),
            stat=b.stat,
            stat_label=market["label"],
            direction=direction,
            goal=goal,
            parlay_id=b.parlay_id,
        ))
        state.persist()
        return {"ok": True, "bet": bet.id}

    @app.delete("/api/bets/{bet_id}")
    def delete_bet(bet_id: str):
        if not state.bets.remove(bet_id):
            raise HTTPException(404, "that bet was already deleted")
        state.persist()
        return {"ok": True}

    @app.post("/api/bets/clear")
    def clear_bets():
        state.bets.clear()
        for sport in state.active_sports:
            state.set_bet_progress(sport, [])
        state.persist()
        return {"ok": True}

    @app.post("/api/parlays")
    def add_parlay(p: NewParlay):
        known = {b.id for b in state.bets.bets}
        legs = [i for i in dict.fromkeys(p.bet_ids) if i in known]
        if not legs:
            raise HTTPException(400, "a parlay needs at least one leg")
        parlay = state.bets.add_parlay(p.name.strip()[:24] or "Parlay", legs)
        state.persist()
        return {"ok": True, "parlay": parlay.id}

    @app.delete("/api/parlays/{parlay_id}")
    def delete_parlay(parlay_id: str, drop_legs: bool = False):
        if not any(p.id == parlay_id for p in state.bets.parlays):
            raise HTTPException(404, "that parlay no longer exists")
        state.bets.remove_parlay(parlay_id, drop_legs=drop_legs)
        state.persist()
        return {"ok": True}

    # -- fantasy ------------------------------------------------------------

    def _fantasy_team_or_404(team_id: str):
        if not any(t.id == team_id for t in state.fantasy.teams):
            raise HTTPException(404, "that team no longer exists")

    @app.post("/api/fantasy/teams")
    def add_fantasy_team(t: NewFantasyTeam):
        if len(state.fantasy.teams) >= MAX_FANTASY_TEAMS:
            raise HTTPException(409, f"That's the most fantasy teams the SportsBug can follow "
                                     f"({MAX_FANTASY_TEAMS}).")
        team = state.fantasy.add_team(t.name)
        state.persist()
        return {"ok": True, "team": team.id}

    @app.delete("/api/fantasy/teams/{team_id}")
    def delete_fantasy_team(team_id: str):
        _fantasy_team_or_404(team_id)
        state.fantasy.remove_team(team_id)
        state.persist()
        return {"ok": True}

    @app.post("/api/fantasy/teams/{team_id}/rename")
    def rename_fantasy_team(team_id: str, t: NewFantasyTeam):
        _fantasy_team_or_404(team_id)
        if not t.name.strip():
            raise HTTPException(400, "give the team a name")
        state.fantasy.rename_team(team_id, t.name)
        state.persist()
        return {"ok": True}

    @app.post("/api/fantasy/players")
    def add_fantasy_player(p: NewFantasyPlayer):
        if p.position not in POSITIONS:
            raise HTTPException(400, f"position must be one of {POSITIONS}")
        _fantasy_team_or_404(p.team_id)
        if len(state.fantasy.players) >= MAX_FANTASY_PLAYERS:
            raise HTTPException(409, "That's the most fantasy players the SportsBug can follow.")
        if not p.athlete_id or not p.name.strip():
            raise HTTPException(400, "pick a player")
        # A team defense has no athlete to point at, so it's keyed by team.
        athlete_id = p.athlete_id
        if p.position == "DEF" and not athlete_id.startswith(DEF_PREFIX):
            athlete_id = DEF_PREFIX + (p.team or athlete_id).upper()

        added = state.fantasy.add_player(p.team_id, FantasyPlayer(
            athlete_id=athlete_id, name=p.name[:24], position=p.position,
            team=(p.team or "").upper(),
            # Switched on from the start: people add the players they want
            # alerts for, and a silent bench default reads as "alerts broken".
            starting=True,
        ))
        if added is None:
            raise HTTPException(409, "That player is already on this team.")
        state.persist()
        return {"ok": True, "player": added.id}

    @app.delete("/api/fantasy/players/{player_id}")
    def delete_fantasy_player(player_id: str):
        if not state.fantasy.remove_player(player_id):
            raise HTTPException(404, "that player was already removed")
        state.persist()
        return {"ok": True}

    @app.post("/api/fantasy/players/{player_id}/starting")
    def toggle_starting(player_id: str):
        on = state.fantasy.toggle_starting(player_id)
        if on is None:
            raise HTTPException(404, "no such player")
        state.persist()
        return {"ok": True, "starting": on}

    def _apply_prefs(prefs, cats, styles, durations):
        for cat, style in (prefs.styles or {}).items():
            if cat in cats and isinstance(style, str) and style in ("full", "banner", "off"):
                styles[cat] = style
        for cat, secs in (prefs.durations or {}).items():
            if cat not in cats:
                continue
            try:
                durations[cat] = max(MIN_DURATION, min(MAX_DURATION, float(secs)))
            except (TypeError, ValueError, OverflowError):
                continue
        state.persist()

    @app.post("/api/fantasy/styles")
    def set_fantasy_styles(p: AlertPrefs):
        _apply_prefs(p, CATEGORIES, state.fantasy_styles, state.fantasy_durations)
        return {"ok": True, "styles": state.fantasy_styles,
                "durations": state.fantasy_durations}

    @app.post("/api/bets/styles")
    def set_bet_styles(p: AlertPrefs):
        _apply_prefs(p, BET_CATEGORIES, state.bet_styles, state.bet_durations)
        return {"ok": True, "styles": state.bet_styles,
                "durations": state.bet_durations}

    def _preview_context(state, sample):
        """The real parlay this preview should page through, or None.

        An earlier version invented a five-leg stand-in when there was no real
        parlay. That was a mistake: a panel showing bets you never placed reads
        as a bug, not a demo, and it hid the actual reason nothing was paging --
        that the ticket didn't exist. If there's no real multi-leg parlay, the
        preview shows the leg alert alone and the API says why.
        """
        for parlay in state.bets.parlays:
            legs = state.bets.legs_of(parlay.id)
            if len(legs) < 2:
                continue
            by_id = {p.bet.id: p for p in state.bet_progress}
            from ..bets import Progress
            out = [by_id.get(b.id) or Progress(b, None, "pending", 0.0, False)
                   for b in legs]
            # Lead with the alert's own leg when it belongs to this ticket, so
            # the highlighted row is the one the alert is about.
            out.sort(key=lambda p: p.bet.id != sample.id)
            return parlay, out
        return None, []

    @app.post("/api/bets/parlay-context")
    def set_parlay_context(p: ParlayContext):
        """Whether a full-screen parlay-leg alert is followed by the whole ticket."""
        if p.enabled is not None:
            state.parlay_context = bool(p.enabled)
        if p.page_seconds is not None:
            # Floored server-side for the same reason the other durations are:
            # a page that flicks past in a second can't be read.
            state.parlay_page_seconds = max(MIN_DURATION,
                                            min(MAX_DURATION, float(p.page_seconds)))
        state.persist()
        return {"ok": True, "parlay_context": state.parlay_context,
                "parlay_page_seconds": state.parlay_page_seconds}

    @app.post("/api/bets/progress-pace")
    def set_progress_pace(p: ProgressPace):
        """Every change, or only at 25/50/75% of the goal."""
        if p.pace not in ("every", "milestones"):
            raise HTTPException(400, "pace must be 'every' or 'milestones'")
        state.bet_progress_pace = p.pace
        state.persist()
        return {"ok": True, "bet_progress_pace": state.bet_progress_pace}

    @app.post("/api/bets/alert-test")
    def test_bet_alert(category: str = "bet_hit"):
        """Preview a bet card without waiting for a real bet to move.

        Built from a REAL bet and its real parlay where there is one, so the
        preview shows the ticket name, "LEG n/N" and -- with the whole-ticket
        option on -- the actual ticket paging after it. Pushed as a moment, the
        same way a real play's cards reach the queue.
        """
        from ..bet_events import BetEvent, PRIORITY as BP, BET_HIT, PARLAY_HIT, add_tickets
        from ..bets import Bet, Parlay, Progress
        from ..moments import Moment
        if category not in BET_CATEGORIES:
            raise HTTPException(400, f"unknown category: {category}")
        style = state.bet_styles.get(category, "full")
        if style == "off":
            raise HTTPException(409, f"{category} alerts are switched off")

        sample = next((b for b in state.bets.bets), None) or Bet(
            sport="nfl", game_id="test", player_id="0", player_name="JERRY JEUDY",
            team="CLE", stat="rec_yds", stat_label="Receiving Yards",
            direction="over", goal=80.0,
        )
        hit = category in (BET_HIT, LEG_HIT, PARLAY_HIT)
        prog = Progress(sample, sample.goal if hit else round(sample.goal * .7),
                        "hit" if hit else "live", 1.0 if hit else .7, False)
        ev = BetEvent(
            kind=category, bet=sample, progress=prog,
            key=f"bet-style-test:{time.time()}",
            priority=BP[category], duration=state.bet_durations.get(category, 5.0),
            style=style, overlay=(style == "banner"),
            before=round(sample.goal * .45), delta=round(sample.goal * .25),
        )

        parlay, legs = _preview_context(state, sample)
        if category != BET_HIT:
            ev.parlay = parlay or Parlay(name="SAMPLE PARLAY")
            ev.legs_total = len(legs) if legs else 3
            ev.legs_hit = sum(1 for p in legs if p.status == "hit") if legs else 2
            ev.leg_no = 1

        cards, note = [ev], ""
        if state.parlay_context and style == "full" and category in (LEG_HIT, PROGRESS):
            if parlay is not None:
                cards = add_tickets(cards, state.bets, {p.bet.id: p for p in legs},
                                    state.parlay_page_seconds, f"test:{time.time()}")
            else:
                note = ("No parlay with more than one leg, so there is no ticket "
                        "to page through — group some bets into a parlay first.")

        queue.push_moment(Moment(game_id="test", key=f"bet-test:{time.time()}",
                                 cards=cards, detected_at=time.time()))
        return {"ok": True, "style": style,
                "seconds": round(sum(c.duration for c in cards), 1),
                "pages": sum(c.context_pages for c in cards), "note": note}

    @app.post("/api/fantasy/test")
    def test_fantasy(category: str = "touchdown"):
        """Fire a sample fantasy alert so a style choice can be previewed."""
        from ..fantasy_events import FantasyEvent, PRIORITY, DURATION
        if category not in CATEGORIES:
            raise HTTPException(400, f"unknown category: {category}")
        style = state.fantasy_styles.get(category, "full")
        if style == "off":
            raise HTTPException(409, f"{category} alerts are switched off")

        tracked = state.fantasy.tracked()
        sample = next(iter(tracked.values()), None)
        samples = {
            "touchdown": "24-yard receiving TD", "big_play": "38-yard pass",
            "touch": "12-yard reception", "kicking": "47-yard field goal",
            "defense": "interception",
        }
        queue.push(FantasyEvent(
            kind=category,
            athlete_id="test",
            player_name=(sample or {}).get("name") or "George Pickens",
            position=(sample or {}).get("position") or "WR",
            teams=(sample or {}).get("teams") or ["Yung Gunz"],
            description=samples[category],
            play_id="test", key=f"fantasy-test:{time.time()}",
            style=style, priority=PRIORITY[category],
            duration=state.fantasy_durations.get(category, DURATION[category]),
            overlay=(style == "banner"),
        ))
        return {"ok": True, "style": style}

    # -- college football ---------------------------------------------------

    @app.post("/api/cfb/filters")
    def set_cfb_filters(f: CFBFilters):
        """Which categories of game to rotate through (top25/top50/conf:<id>)."""
        valid = {"all", "top25", "top50"}
        valid |= {f"conf:{c['id']}" for c in cfb_conferences()}
        state.cfb_filters = [x for x in (f.filters or []) if x in valid]
        state.persist()
        return {"ok": True, "filters": state.cfb_filters}

    @app.get("/api/cfb/teams")
    def cfb_teams():
        """FBS teams grouped by conference, for the favorites picker.

        134-odd teams as one flat list is unusable, so the picker gets them
        pre-grouped the way someone actually thinks about college football.
        """
        return {"conferences": cfb_teams_by_conference()}

    @app.post("/api/mode/{mode}")
    def set_mode(mode: str):
        """Focus a sport's settings, and leave lifestyle mode if it's on.

        Which sports are actually in the rotation is still /api/sports' job --
        this doesn't touch that. But picking a sport up top IS how you get out
        of lifestyle mode, so that much belongs here rather than in a second
        request the client has to remember to send.
        """
        try:
            state.set_mode(mode)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if state.lifestyle_mode:
            state.lifestyle_mode = False
            # Anything queued belongs to the mode being left behind.
            queue.clear()
        state.persist()
        return state.snapshot(
            now_showing=display.get("current_id"), alert_info=display.get("alert"),
            now_screen=display.get("current_screen"),
        )

    @app.post("/api/sports")
    def set_sports(s: ActiveSports):
        """Which sports the panel cycles, in rotation order."""
        picked = state.set_active_sports(s.sports or [])
        state.persist()
        return {"ok": True, "active_sports": picked}

    @app.post("/api/sports/{sport}")
    def toggle_sport(sport: str):
        """Toggle one sport on or off without resending the whole list."""
        if sport not in SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        active = state.active_sports
        if sport in active:
            active = [s for s in active if s != sport]
        else:
            # Appended, so the newest sport rotates last and the block order
            # people already have stays put.
            active = active + [sport]
        picked = state.set_active_sports(active)
        state.persist()
        return {"ok": True, "active_sports": picked}

    @app.post("/api/schedule_mode/{on}")
    def set_schedule_mode(on: str):
        """When nothing is live, cycle upcoming games instead of sitting idle."""
        state.schedule_mode = on not in ("0", "false", "off")
        state.persist()
        return {"ok": True, "schedule_mode": state.schedule_mode}

    @app.post("/api/pin/{game_id}")
    def pin(game_id: str):
        # Same id twice is a toggle -- one control, two intents.
        if game_id != state.pinned_id and not any(
                g.id == game_id for g in state.games + state.recap_games()):
            raise HTTPException(404, "that game isn't on the schedule any more")
        state.pinned_id = None if state.pinned_id == game_id else game_id
        return {"ok": True, "pinned_id": state.pinned_id}

    @app.post("/api/pin")
    def unpin():
        state.pinned_id = None
        return {"ok": True, "pinned_id": None}

    @app.post("/api/replay/{recording_id}")
    def set_replay(recording_id: str):
        """`live` leaves replay mode; any other id starts that recording."""
        if recording_id != "live":
            from ..sources.replay import list_recordings
            if not any(r.get("id") == recording_id for r in list_recordings()):
                raise HTTPException(404, "no such recording")
        state.replay_id = None if recording_id == "live" else recording_id
        state.pinned_id = None
        # Replay is an NFL-only concept; don't blank the other sports' games.
        state.invalidate_source("nfl")
        return {"ok": True, "replay_id": state.replay_id}

    @app.post("/api/next")
    def next_game():
        """Advance the rotation immediately."""
        display["advance"] = True
        return {"ok": True}

    # -- wi-fi ----------------------------------------------------------
    # Reachable both ways round: over the setup hotspot when there's no
    # network yet, and over the real network afterwards to move it to a
    # different one.

    @app.get("/api/wifi")
    def wifi_status():
        from .. import wifi
        return {**wifi.status(), "known": wifi.known(),
                "hotspot_ssid": wifi.HOTSPOT_SSID}

    @app.get("/api/wifi/scan")
    def wifi_scan():
        from .. import wifi
        if not wifi.available():
            raise HTTPException(501, "Wi-Fi control needs NetworkManager (nmcli)")
        return {"networks": wifi.scan()}

    @app.post("/api/wifi/connect")
    def wifi_connect(c: WifiCredentials):
        from .. import wifi
        if not wifi.available():
            raise HTTPException(501, "Wi-Fi control needs NetworkManager (nmcli)")
        if not c.ssid.strip():
            raise HTTPException(400, "pick a network")
        ssid = c.ssid.strip()
        password = c.password or None
        if password is not None and not 8 <= len(password) <= 64:
            raise HTTPException(400, "Wi-Fi passwords are 8 to 63 characters.")

        # Answer FIRST, join afterwards.
        #
        # Joining drops the hotspot, and the browser asking for this is almost
        # always ON that hotspot -- so the moment the radio flips, the phone's
        # connection to this server dies. Doing the work inline meant the
        # response could never be delivered: the request hung until the phone
        # gave up, and from the user's side clicking Join did nothing at all,
        # with no message, no error and no clue whether it had worked.
        #
        # So the handler returns immediately and the join runs on a thread,
        # after a beat long enough for this response to actually reach the
        # phone. The outcome lands in state.network, which the panel shows and
        # the page picks up once it is back on a network that can see it.
        def _join():
            time.sleep(1.0)
            # The outcome is recorded inside wifi.connect() and carried on
            # every status() from then on, so it survives the watcher's
            # refresh and is still there when the phone gets back.
            wifi.connect(ssid, password)
            state.set_network({**wifi.status(), "known": wifi.known()})

        threading.Thread(target=_join, name="wifi-join", daemon=True).start()
        return {"ok": True, "pending": True,
                "detail": f"Joining {ssid} -- the hotspot is going down now."}

    @app.post("/api/wifi/forget/{ssid}")
    def wifi_forget(ssid: str):
        from .. import wifi
        if not wifi.available():
            raise HTTPException(501, "Wi-Fi control needs NetworkManager (nmcli)")
        if ssid not in wifi.known():
            raise HTTPException(404, "that network isn't saved")
        ok = wifi.forget(ssid)
        state.set_network({**wifi.status(), "known": wifi.known()})
        return {"ok": ok}

    @app.post("/api/wifi/hotspot/{on}")
    def wifi_hotspot(on: str):
        """Raise or drop the setup hotspot by hand, for testing it."""
        from .. import wifi
        if not wifi.available():
            raise HTTPException(501, "Wi-Fi control needs NetworkManager (nmcli)")
        if on in ("0", "false", "off"):
            result = wifi.stop_hotspot()
            state.set_network({**wifi.status(), "known": wifi.known()})
            return {"ok": result, **state.network}
        ok, detail = wifi.start_hotspot()
        state.set_network({**wifi.status(), "known": wifi.known()})
        return {"ok": ok, "detail": detail, **state.network}

    # -- lifestyle ------------------------------------------------------

    @app.post("/api/weather/location")
    def set_weather_location(loc: WeatherLocation):
        from ..sources import weather as weather_source
        if not loc.location.strip():
            raise HTTPException(400, "enter a city or ZIP code")
        result = weather_source.geocode(loc.location)
        if result is None:
            raise HTTPException(404, f"Couldn't find {loc.location.strip()}. Check the spelling, "
                                     "or try a nearby city.")
        state.weather_location = loc.location.strip()
        state.set_weather_location(result["lat"], result["lon"], result["name"])
        return {"ok": True, "resolved_name": result["name"]}

    @app.post("/api/countdowns")
    def add_countdown(c: NewCountdown):
        import datetime
        try:
            datetime.datetime.fromisoformat(c.target_iso)
        except ValueError:
            raise HTTPException(400, "pick a date and time")
        if len(state.countdowns) >= MAX_COUNTDOWNS:
            raise HTTPException(409, f"That's the most countdowns the SportsBug can keep "
                                     f"({MAX_COUNTDOWNS}). Delete an old one first.")
        cd = state.add_countdown(c.label, c.target_iso)
        return {"ok": True, "countdown": cd["id"]}

    @app.delete("/api/countdowns/{countdown_id}")
    def delete_countdown(countdown_id: str):
        if not state.remove_countdown(countdown_id):
            raise HTTPException(404, "that countdown was already deleted")
        return {"ok": True}

    @app.post("/api/faces")
    def add_face(f: NewFace):
        from ..render import lifestyle_faces
        if f.layout not in lifestyle_faces.LAYOUTS:
            raise HTTPException(400, f"unknown layout: {f.layout}")
        if len(state.faces) >= MAX_FACES:
            raise HTTPException(409, "That's the most faces the SportsBug can keep.")
        n = lifestyle_faces.slot_count(f.layout)
        valid_cd_ids = {c["id"] for c in state.countdowns}
        slots = []
        for i in range(n):
            slot = f.slots[i] if i < len(f.slots) else None
            if slot is None or slot.kind not in lifestyle_faces.COMPLICATIONS:
                slots.append({})
                continue
            entry = {"kind": slot.kind}
            if slot.kind == "countdown":
                entry["countdown_id"] = slot.countdown_id if slot.countdown_id in valid_cd_ids else None
            slots.append(entry)
        face = state.add_face(f.name, f.layout, slots)
        return {"ok": True, "face": face["id"]}

    @app.delete("/api/faces/{face_id}")
    def delete_face(face_id: str):
        if not state.remove_face(face_id):
            raise HTTPException(404, "no such face")
        return {"ok": True}

    @app.post("/api/faces/{face_id}/active")
    def toggle_face_active(face_id: str, active: bool = True):
        ok = state.set_face_active(face_id, active)
        if not ok:
            raise HTTPException(404, "no such face")
        return {"ok": True, "active": active}

    # -- the wall (v2) ---------------------------------------------------

    def _png(data: bytes) -> Response:
        return Response(data, media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.put("/api/wall")
    def wall_settings_put(patch: dict):
        """Change the wall's settings -- any subset of them."""
        return {"ok": True, "wall": state.set_wall(patch)}

    @app.get("/api/wall/designs/{key}.png")
    def wall_design_png(key: str):
        """A clock design drawn with the current colour and format, for the
        gallery. Cached by the renderer like any face."""
        from ..wall import designs
        from ..wall import render as wall_render
        from ..wall import settings as ws
        if key not in designs.DESIGNS:
            raise HTTPException(404, "no such design")
        s = ws.clean({"design": key}, state.wall)
        face = ws.build({**s, "show": {k: False for k in ws.EXTRAS}}, [])[0]
        return _png(wall_render.png({**face, "id": "design-" + key}, state))

    # -- the owner's own faces (the face editor) --

    def _face_body(face: dict) -> dict:
        """A face from the page, with a template that's at least a name --
        faces.clean_face looks it up in a dict, and a list there would 500."""
        if not isinstance(face.get("template"), (str, type(None))):
            face = {**face, "template": None}
        return face

    @app.post("/api/wall/faces")
    def wall_create(face: dict):
        """Create a face. Send `template` alone to start from one."""
        from ..wall import faces as fc
        face = _face_body(face)
        if len(state.wall_custom) >= MAX_FACES:
            raise HTTPException(409, f"That's the most faces the SportsBug can keep ({MAX_FACES}). "
                                     "Delete one first.")
        tpl = face.get("template")
        if isinstance(tpl, str) and tpl in fc.TEMPLATES and not face.get("widgets"):
            face = {**fc.from_template(face["template"], face.get("name"),
                                       state.wall["color"]),
                    **{k: v for k, v in face.items() if k in ("color", "accent")}}
        face.pop("id", None)
        saved = state.save_wall_face(face)
        if saved is None:
            raise HTTPException(400, "that isn't a face")
        return {"ok": True, "face": saved}

    def _custom(face_id: str) -> dict:
        face = next((f for f in state.wall_custom if f["id"] == face_id), None)
        if face is None:
            raise HTTPException(404, "no such face")
        return face

    @app.put("/api/wall/faces/{face_id}")
    def wall_update(face_id: str, face: dict):
        _custom(face_id)
        saved = state.save_wall_face({**_face_body(face), "id": face_id})
        if saved is None:
            raise HTTPException(400, "that isn't a face")
        return {"ok": True, "face": saved}

    @app.delete("/api/wall/faces/{face_id}")
    def wall_delete(face_id: str):
        if not state.delete_wall_face(face_id):
            raise HTTPException(404, "that face was already deleted")
        return {"ok": True}

    @app.post("/api/wall/faces/{face_id}/active")
    def wall_active(face_id: str, active: bool = True):
        state.save_wall_face({**_custom(face_id), "active": active})
        return {"ok": True, "active": active}

    @app.post("/api/wall/order")
    def wall_order(o: WallOrder):
        state.order_wall_faces(o.ids)
        return {"ok": True}

    @app.post("/api/wall/preview")
    def wall_preview(p: WallPreview):
        """Render a face that hasn't been saved -- the editor's live view."""
        from ..wall import render as wall_render
        face = wall_render.clean(_face_body(p.face), state)
        if p.panel:
            display["wall_preview"] = (face, time.time() + 20)
        return _png(wall_render.png(face, state, fresh=True))

    @app.post("/api/wall/preview/stop")
    def wall_preview_stop():
        display["wall_preview"] = None
        return {"ok": True}

    @app.post("/api/wall/faces/{face_id}/show")
    def wall_show(face_id: str):
        """Put this face on the panel now -- switching to the wall if needed."""
        face = state.wall_face(face_id)
        if face is None:
            raise HTTPException(404, "no such face")
        if not face.get("active"):
            state.save_wall_face({**face, "active": True})
        if not state.lifestyle_mode:
            state.lifestyle_mode = True
            queue.clear()
            state.persist()
        display["goto"] = "wall:" + face_id
        return {"ok": True}

    @app.get("/api/wall/faces/{face_id}/preview.png")
    def wall_face_png(face_id: str):
        from ..wall import render as wall_render
        face = state.wall_face(face_id)
        if face is None:
            raise HTTPException(404, "no such face")
        return _png(wall_render.png(face, state))

    @app.get("/api/wall/now.png")
    def wall_now_png(request: Request):
        """What the wall is showing right now, for the control center's
        live view. 204 when the panel isn't on the wall, and 304 when the
        picture hasn't changed since the page last asked -- the page polls
        every two seconds and a clock changes once a minute."""
        from ..wall import render as wall_render
        preview = display.get("wall_preview")
        if preview and preview[1] > time.time():
            face = preview[0]
        else:
            key = display.get("current_screen") or ""
            face = state.wall_face(key[5:]) if state.lifestyle_mode and key.startswith("wall:") else None
        if face is None:
            return Response(status_code=204)
        tag = wall_render.tag(face, state)
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers={"ETag": tag})
        resp = _png(wall_render.png(face, state, fresh=face is (preview or (None,))[0]))
        resp.headers["ETag"] = tag
        return resp

    @app.get("/api/wall/teams")
    def wall_teams(sport: str):
        """Teams for a team widget's picker."""
        if sport not in SPORTS:
            raise HTTPException(400, f"unknown sport: {sport}")
        if sport == "cfb":
            return {"teams": [{"abbrev": t["abbrev"], "name": t["name"], "group": g["name"]}
                              for g in cfb_teams_by_conference() for t in g["teams"]]}
        from ..sources.teams import teams as team_roster_for
        return {"teams": [{"abbrev": t["abbrev"], "name": f"{t['location']} {t['name']}",
                           "group": t.get("group", "")} for t in team_roster_for(sport)]}

    @app.post("/api/settings")
    def settings(s: Settings):
        refetch = None   # sport whose source needs rebuilding, if any

        # Refuse a bad value before changing anything, so a rejected request
        # never leaves half of itself applied.
        if s.mlb_date:
            import datetime
            try:
                datetime.date.fromisoformat(s.mlb_date)
            except ValueError:
                raise HTTPException(400, "mlb_date must look like 2026-07-04")
        if s.weather_units is not None and s.weather_units not in ("f", "c"):
            raise HTTPException(400, "weather_units must be 'f' or 'c'")
        if s.schedule_look is not None:
            from ..render.schedule_bug import LOOKS
            if s.schedule_look not in LOOKS:
                raise HTTPException(400, f"unknown look: {s.schedule_look}")
        if s.clock_style is not None:
            from ..render import lifestyle_clock
            if s.clock_style not in lifestyle_clock.STYLES:
                raise HTTPException(400, f"unknown clock style: {s.clock_style}")
        if (s.parlay_legs_per_page is not None
                and s.parlay_legs_per_page not in LEGS_PER_PAGE_CHOICES):
            raise HTTPException(400, "parlay_legs_per_page must be "
                                + " or ".join(map(str, LEGS_PER_PAGE_CHOICES)))

        if s.rotate_seconds is not None:
            state.rotate_seconds = max(2.0, min(120.0, s.rotate_seconds))
        if s.brightness is not None:
            state.brightness = max(1, min(100, s.brightness))
            display["brightness_dirty"] = True
        if s.include_finished is not None:
            state.include_finished = s.include_finished
        if s.bets_in_rotation is not None:
            state.bets_in_rotation = s.bets_in_rotation
        if s.parlay_legs_per_page is not None:
            state.parlay_legs_per_page = s.parlay_legs_per_page
        if s.schedule_with_live is not None:
            state.schedule_with_live = {sp: bool(s.schedule_with_live.get(sp,
                                       state.schedule_with_live.get(sp, False)))
                                       for sp in SPORTS}
        if s.recap is not None:
            state.recap = {sp: bool(s.recap.get(sp, state.recap.get(sp, False))) for sp in SPORTS}
            state.recap_generation += 1
        if s.schedule_look is not None:
            from ..render.schedule_bug import LOOKS
            if s.schedule_look not in LOOKS:
                raise HTTPException(400, f"unknown look: {s.schedule_look}")
            state.schedule_look = s.schedule_look
        if s.favorites_only is not None:
            state.favorites_only = {sp: bool(s.favorites_only.get(sp,
                                    state.favorites_only.get(sp, False)))
                                    for sp in SPORTS}
        if s.show_logos is not None:
            state.show_logos = {sp: bool(s.show_logos.get(sp, state.show_logos.get(sp)))
                                for sp in SPORTS}
            from ..render import logos
            logos.set_enabled(state.show_logos)
        if s.alerts_enabled is not None:
            state.alerts_enabled = s.alerts_enabled
            if not s.alerts_enabled:
                queue.clear()
        if s.alert_seconds is not None:
            state.alert_seconds = max(2.0, min(60.0, s.alert_seconds))
        if s.broadcast_delay is not None:
            state.broadcast_delay = max(0.0, min(300.0, s.broadcast_delay))
        if s.replay_speed is not None:
            state.replay_speed = max(0.5, min(60.0, s.replay_speed))
            # Speed is baked into the source at construction, so rebuild it.
            if state.replay_id:
                refetch = "nfl"

        # Switching modes, or muting sports in lifestyle mode, drops anything
        # already queued: an alert from the mode you just left arriving a
        # moment later is exactly what the switch was meant to stop.
        if s.lifestyle_mode is not None and s.lifestyle_mode != state.lifestyle_mode:
            state.lifestyle_mode = s.lifestyle_mode
            queue.clear()
        if s.lifestyle_alerts is not None and s.lifestyle_alerts != state.lifestyle_alerts:
            state.lifestyle_alerts = s.lifestyle_alerts
            if not s.lifestyle_alerts:
                queue.clear()
        if s.clock_enabled is not None:
            state.clock_enabled = s.clock_enabled
        if s.clock_style is not None:
            from ..render import lifestyle_clock
            if s.clock_style not in lifestyle_clock.STYLES:
                raise HTTPException(400, f"unknown clock style: {s.clock_style}")
            state.clock_style = s.clock_style
        if s.clock_seconds is not None:
            state.clock_seconds = s.clock_seconds
        if s.clock_show_date is not None:
            state.clock_show_date = s.clock_show_date
        if s.clock_analog_digital is not None:
            state.clock_analog_digital = s.clock_analog_digital

        # Colours and sizes are merged per screen rather than replaced, so the
        # UI can send just the swatch that changed. Validation lives in
        # lifestyle_theme so this and the config loader can't disagree.
        from ..render import lifestyle_theme as _theme
        if s.lifestyle_colors is not None:
            bad = _theme.apply_colors(state.lifestyle_colors, s.lifestyle_colors,
                                      strict=True)
            if bad:
                raise HTTPException(400, f"bad color: {bad[0]!r}")
        if s.lifestyle_scale is not None:
            bad = _theme.apply_scale(state.lifestyle_scale, s.lifestyle_scale)
            if bad:
                raise HTTPException(400, f"bad scale: {bad[0]!r}")

        if s.weather_enabled is not None:
            state.weather_enabled = s.weather_enabled
        for field in ("weather_show_time", "weather_show_conditions",
                      "weather_show_hilo", "weather_show_sun"):
            value = getattr(s, field)
            if value is not None:
                setattr(state, field, value)
        if s.weather_units is not None:
            if s.weather_units not in ("f", "c"):
                raise HTTPException(400, "weather_units must be 'f' or 'c'")
            if s.weather_units != state.weather_units:
                state.weather_units = s.weather_units
                # The reading on file is in the OLD unit. Relabelling it would
                # put "94°C" on the panel, so refetch instead of waiting out
                # the quarter-hour timer.
                state.invalidate_weather()
        if s.message_enabled is not None:
            state.message_enabled = s.message_enabled
        if s.message_text is not None:
            state.message_text = s.message_text[:200]
        if s.wall_rotate_seconds is not None:
            state.wall_rotate_seconds = max(3.0, min(600.0, float(s.wall_rotate_seconds)))

        # Anything that changes what the source asks for needs a fresh fetch.
        # Each source parameter belongs to one sport, so only that sport's
        # games are dropped -- changing the NFL week shouldn't blank baseball.
        refetch_sports = set()
        for field, attr, sport in (
            ("nfl_seasontype", "nfl_seasontype", "nfl"),
            ("nfl_year", "nfl_year", "nfl"),
            ("nfl_week", "nfl_week", "nfl"),
            ("mlb_date", "mlb_date", "mlb"),
        ):
            val = getattr(s, field)
            if val is not None and getattr(state, attr) != val:
                setattr(state, attr, val or None)
                refetch_sports.add(sport)

        if refetch:
            refetch_sports.add(refetch)
        for sport in refetch_sports:
            state.invalidate_source(sport)

        state.persist()
        return state.snapshot(
            now_showing=display.get("current_id"), alert_info=display.get("alert"),
            now_screen=display.get("current_screen"),
        )

    return app
