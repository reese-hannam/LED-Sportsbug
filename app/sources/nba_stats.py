"""NBA player-prop stats and rosters -- ESPN's public summary / roster endpoints.

Basketball props work the way baseball's do: the box score is polled with the
scoreboard and diffed cycle to cycle (see tracker.py), rather than driven play
by play the way football's are. A basket moves a number on the box score within
a poll or two, and there is no NBA play feed worth following for this.

ESPN's NBA box score is a single stat table per team: one list of column keys,
and per athlete a parallel list of strings. Shooting columns are compound
cells -- "9-12" for threes is made-attempted -- so they are split, never parsed
whole. A player who did not play has `didNotPlay` set and an EMPTY stats list,
and that has to stay "no line at all", not a row of zeros: an under on a
scratched player is a very different thing from an under on someone who played
twenty minutes and scored nothing.

Same caching shape as mlb_stats: one fetch per game per TTL serves every prop
tracked in that game, and team rosters are cached for an hour.
"""

import time

import requests

from .base import get_json, trim_oldest

SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
ROSTER = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team}/roster"
DEPTHCHART = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team}/depthcharts"

# Same as baseball: short enough that a bucket shows up within a poll or two,
# long enough that ten props in one game are still one request.
STATS_TTL = 15.0
ROSTER_TTL = 3600.0
# An empty roster is almost always a failed request -- see nfl_stats.EMPTY_TTL.
EMPTY_TTL = 30.0

# A full slate is 15 games; the process runs all season. Oldest go first.
SUMMARY_CACHE_MAX = 32
ROSTER_CACHE_MAX = 40

# ESPN's abbreviations (GS, NY, SA, NO, UTAH, WSH) are canonical here, because
# the scoreboard is where NBA games come from. The roster endpoint happens to
# accept some league-style aliases (GSW) and rejects others (UTA, 400), so
# they're all mapped rather than relying on which ones ESPN tolerates.
_ABBREV_ALIASES = {
    "GSW": "GS", "NYK": "NY", "SAS": "SA", "NOP": "NO", "UTA": "UTAH",
    "WAS": "WSH", "BRK": "BKN", "PHO": "PHX", "CHO": "CHA",
}

# See nfl_stats.py for what `short`, `positions`, `components` and `fixed_goal`
# are for. Basketball has no position split worth making -- a center gets
# assist props and a point guard gets rebound props -- so every market lists
# every position. Codes are ESPN's: the roster says G/F/C, the depth chart (and
# so the curated roster) says PG/SG/SF/PF/C.
_ALL = ("PG", "SG", "SF", "PF", "C", "G", "F")

STAT_CATALOG = [
    # -- single stats -----------------------------------------------------
    {"key": "points", "label": "Points", "short": "PTS",
     "category": "scoring", "positions": _ALL},
    {"key": "rebounds", "label": "Rebounds", "short": "REB",
     "category": "scoring", "positions": _ALL},
    {"key": "assists", "label": "Assists", "short": "AST",
     "category": "scoring", "positions": _ALL},
    {"key": "threes", "label": "Threes Made", "short": "3PM",
     "category": "scoring", "positions": _ALL},
    {"key": "steals", "label": "Steals", "short": "STL",
     "category": "defense", "positions": _ALL},
    {"key": "blocks", "label": "Blocks", "short": "BLK",
     "category": "defense", "positions": _ALL},
    {"key": "turnovers", "label": "Turnovers", "short": "TO",
     "category": "misc", "positions": _ALL},

    # -- combined markets -------------------------------------------------
    {"key": "pts_reb_ast", "label": "Points + Rebounds + Assists",
     "short": "PTS+R+A", "category": "combined", "positions": _ALL,
     "components": ("points", "rebounds", "assists")},
    {"key": "pts_reb", "label": "Points + Rebounds", "short": "PTS+REB",
     "category": "combined", "positions": _ALL,
     "components": ("points", "rebounds")},
    {"key": "pts_ast", "label": "Points + Assists", "short": "PTS+AST",
     "category": "combined", "positions": _ALL,
     "components": ("points", "assists")},
    {"key": "reb_ast", "label": "Rebounds + Assists", "short": "REB+AST",
     "category": "combined", "positions": _ALL,
     "components": ("rebounds", "assists")},
    {"key": "stl_blk", "label": "Steals + Blocks", "short": "STL+BLK",
     "category": "combined", "positions": _ALL,
     "components": ("steals", "blocks")},

    # -- yes/no markets ---------------------------------------------------
    # Like anytime TD: the only question is "did it happen?", so the goal is
    # fixed at 1 and the value is 0 or 1. Not a `components` sum -- ten points
    # and ten rebounds is one double-double, not two -- so these are derived
    # in _milestones() instead of apply_combos().
    {"key": "double_double", "label": "Double-Double", "short": "DBL DBL",
     "category": "milestones", "positions": _ALL, "fixed_goal": 1},
    {"key": "triple_double", "label": "Triple-Double", "short": "TRPL DBL",
     "category": "milestones", "positions": _ALL, "fixed_goal": 1},
]

# Box-score column -> stat key. Matched on ESPN's `keys` (stable, descriptive)
# first, falling back to the display `labels` in case a payload lacks keys.
_KEY_MAP = {
    "points": "points",
    "rebounds": "rebounds",
    "assists": "assists",
    "steals": "steals",
    "blocks": "blocks",
    "turnovers": "turnovers",
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted": "threes",
}
_LABEL_MAP = {
    "PTS": "points", "REB": "rebounds", "AST": "assists", "STL": "steals",
    "BLK": "blocks", "TO": "turnovers", "3PT": "threes",
}

# The five categories a double/triple-double counts across.
_MILESTONE_STATS = ("points", "rebounds", "assists", "steals", "blocks")

_COMBOS = {s["key"]: s["components"] for s in STAT_CATALOG if s.get("components")}


def _to_float(value):
    """A float, or None for a blank / '--' / unparseable cell -- never 0."""
    if value is None:
        return None
    text = value.strip() if isinstance(value, str) else str(value)
    if not text or text == "--":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _made(value):
    """Left half of a made-attempted cell: '9-12' -> 9.0. A plain number is
    taken as-is, so a payload that ever reports threes as one figure still
    parses."""
    if value is None:
        return None
    text = value.strip() if isinstance(value, str) else str(value)
    if "-" in text[1:]:  # [1:] so a leading minus sign isn't taken as the split
        return _to_float(text.split("-", 1)[0])
    return _to_float(text)


def apply_combos(stats: dict) -> dict:
    """Add the combined markets. Same rule as nfl_stats.apply_combos: a missing
    component is zero, but all-missing stays absent."""
    for key, components in _COMBOS.items():
        present = [stats[c] for c in components if stats.get(c) is not None]
        if present:
            stats[key] = float(sum(present))
    return stats


def _milestones(stats: dict) -> dict:
    """Double- and triple-double, as 0/1. Only counted from categories that
    are actually present, and left absent when none are -- a player with no
    line hasn't missed a double-double yet, he hasn't played."""
    present = [stats[k] for k in _MILESTONE_STATS if stats.get(k) is not None]
    if present:
        tens = sum(1 for v in present if v >= 10)
        stats["double_double"] = 1.0 if tens >= 2 else 0.0
        stats["triple_double"] = 1.0 if tens >= 3 else 0.0
    return stats


def _columns(block: dict) -> list:
    """Stat key (or None) for each column of a box-score table."""
    keys = block.get("keys") or []
    labels = block.get("labels") or block.get("names") or []
    if keys:
        return [_KEY_MAP.get(k) for k in keys]
    return [_LABEL_MAP.get(lab) for lab in labels]


def _parse_line(columns: list, cells: list) -> dict:
    out: dict = {}
    for key, raw in zip(columns, cells):
        if not key:
            continue
        val = _made(raw) if key == "threes" else _to_float(raw)
        if val is not None:
            out[key] = val
    return out


def _iter_athletes(summary: dict):
    """Yields (team_abbrev, columns, entry) for every athlete row in the box
    score. Defensive against any missing/odd shape."""
    try:
        teams = (summary or {}).get("boxscore", {}).get("players") or []
    except AttributeError:
        return
    for team_block in teams:
        if not isinstance(team_block, dict):
            continue
        abbrev = ((team_block.get("team") or {}).get("abbreviation")) or ""
        for block in team_block.get("statistics") or []:
            if not isinstance(block, dict):
                continue
            columns = _columns(block)
            for entry in block.get("athletes") or []:
                if isinstance(entry, dict):
                    yield abbrev, columns, entry


def _has_line(entry: dict) -> bool:
    """Did this player actually get on the floor? A DNP arrives with
    didNotPlay set and an empty stats list; a bench player who hasn't checked
    in yet has no stats either."""
    return bool(entry.get("stats")) and not entry.get("didNotPlay")


def player_stats(summary: dict, player_id) -> dict:
    """{stat_key: float} for one player. {} until he has a real stat line."""
    if not summary or player_id is None:
        return {}
    player_id = str(player_id)
    try:
        for _abbrev, columns, entry in _iter_athletes(summary):
            if str((entry.get("athlete") or {}).get("id")) != player_id:
                continue
            if not _has_line(entry):
                return {}
            result = _parse_line(columns, entry.get("stats") or [])
            # Milestones read the singles, so they go first; combos never
            # include them, so the order between the two doesn't matter.
            return apply_combos(_milestones(result))
        return {}
    except (TypeError, KeyError, ValueError, AttributeError):
        return {}


def game_players(summary: dict) -> list:
    """Everyone in the box score with a stat line -- for the picker."""
    out: list = []
    seen: set = set()
    try:
        for abbrev, _columns_, entry in _iter_athletes(summary):
            if not _has_line(entry):
                continue
            athlete = entry.get("athlete") or {}
            pid = athlete.get("id")
            if not pid or str(pid) in seen:
                continue
            seen.add(str(pid))
            out.append({
                "id": str(pid),
                "name": athlete.get("displayName", ""),
                "team": abbrev,
                "position": (athlete.get("position") or {}).get("abbreviation", ""),
                "categories": ["box"],
            })
    except (TypeError, KeyError, ValueError, AttributeError):
        return []
    return out


class NBAPlayerStats:
    """TTL-cached fetcher over ESPN's game summary. One request per game per
    TTL window, however many props are tracked in it."""

    def __init__(self, ttl: float = STATS_TTL):
        self._ttl = ttl
        self._cache: dict = {}
        self._session = requests.Session()

    def _summary(self, event_id) -> dict:
        key = str(event_id)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self._ttl:
            return hit[1]

        summary: dict = {}
        try:
            data = get_json(self._session, SUMMARY, {"event": key})
            # Keep only the player tables. The full summary carries plays, win
            # probability, news and odds, and this lives for hours.
            box = data.get("boxscore") or {}
            summary = {"boxscore": {"players": box.get("players") or []}}
        except (requests.RequestException, ValueError, AttributeError):
            # A failed lookup must never take the scoreboard down -- serve the
            # last good box score, re-stamped so a down endpoint is retried
            # once per TTL rather than on every prop of every poll.
            if hit:
                self._cache[key] = (time.time(), hit[1])
                return hit[1]
            summary = {}

        self._cache.pop(key, None)  # re-insert as newest
        self._cache[key] = (time.time(), summary)
        trim_oldest(self._cache, SUMMARY_CACHE_MAX)
        return summary

    def stats_for(self, event_id, player_id) -> dict:
        try:
            return player_stats(self._summary(event_id), player_id)
        except Exception:
            return {}

    def players_in(self, event_id) -> list:
        try:
            return game_players(self._summary(event_id))
        except Exception:
            return []


def _canonical(team_abbrev: str) -> str:
    abbrev = (team_abbrev or "").upper().strip()
    return _ABBREV_ALIASES.get(abbrev, abbrev)


def _fresh(entry, ttl: float) -> bool:
    """Is a cached (fetched_at, value) still good? Empty values expire fast."""
    if not entry:
        return False
    fetched_at, value = entry
    return time.time() - fetched_at < (ttl if value else EMPTY_TTL)


class _Roster:
    """TTL-cached team roster, keyed by ESPN's abbreviation. The roster URL
    takes the abbreviation directly, so no team-id lookup is needed."""

    def __init__(self, ttl: float = ROSTER_TTL):
        self._ttl = ttl
        self._session = requests.Session()
        self._cache: dict = {}

    def get(self, team_abbrev: str) -> list:
        abbrev = _canonical(team_abbrev)
        if not abbrev:
            return []

        hit = self._cache.get(abbrev)
        if _fresh(hit, self._ttl):
            return hit[1]

        players: list = []
        try:
            payload = get_json(self._session, ROSTER.format(team=abbrev.lower()))
            for item in payload.get("athletes") or []:
                if not isinstance(item, dict):
                    continue
                # The NBA roster is a flat list; the NFL one is grouped by
                # side of the ball. Accept both, in case ESPN ever aligns them.
                for a in item.get("items") or [item]:
                    if not isinstance(a, dict) or not a.get("id"):
                        continue
                    players.append({
                        "id": str(a["id"]),
                        "name": a.get("displayName") or a.get("fullName", ""),
                        "position": (a.get("position") or {}).get("abbreviation", ""),
                    })
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            # Keep serving the last good roster rather than an empty picker.
            if hit:
                return hit[1]
            players = []

        self._cache[abbrev] = (time.time(), players)
        trim_oldest(self._cache, ROSTER_CACHE_MAX)
        return players


_roster_cache = _Roster()


def roster(team_abbrev: str) -> list:
    """[{'id','name','position'}] for a team, TTL-cached (~1hr). ESPN's own
    abbreviations (GS, NY, UTAH) plus common aliases (GSW, NYK, UTA)."""
    return _roster_cache.get(team_abbrev)


# -- curated roster: the rotation, starters first -----------------------------
#
# An NBA roster is only ~18 deep, but a third of it is two-way and end-of-bench
# players nobody writes a prop on. ESPN's depth chart ranks each of the five
# spots, so the starters are rank 0 at pg/sg/sf/pf/c and the first man off the
# bench is rank 1. Players appear at several spots (a combo guard is listed at
# both pg and sg), so the merge goes by RANK across all five spots and keeps a
# player at the first spot he's reached at -- which puts every starter at his
# starting position. Injured players sink to the bottom of ESPN's lists, so a
# star who's out won't be offered here; "Show every player" still has him.

CURATED_SLOTS = ("pg", "sg", "sf", "pf", "c")
# Per spot: the starter and his backup -- ten players, the real rotation.
CURATED_DEPTH = 2


class _DepthChart:
    def __init__(self, ttl: float = ROSTER_TTL):
        self._ttl = ttl
        self._cache: dict = {}
        self._session = requests.Session()

    def _slots(self, abbrev: str) -> dict:
        """slot_key -> depth-ordered [{'id','name'}]."""
        hit = self._cache.get(abbrev)
        if _fresh(hit, self._ttl):
            return hit[1]

        slots: dict = {}
        try:
            payload = get_json(self._session, DEPTHCHART.format(team=abbrev.lower()))
            for chart in payload.get("depthchart") or []:
                for key, pos in ((chart or {}).get("positions") or {}).items():
                    athletes = [
                        {"id": str(a["id"]), "name": a.get("displayName", "")}
                        for a in (pos or {}).get("athletes") or []
                        if isinstance(a, dict) and a.get("id")
                    ]
                    if athletes and (key not in slots or len(athletes) > len(slots[key])):
                        slots[key] = athletes
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            if hit:
                return hit[1]
            slots = {}

        self._cache[abbrev] = (time.time(), slots)
        trim_oldest(self._cache, ROSTER_CACHE_MAX)
        return slots

    def curated(self, team_abbrev: str) -> list:
        abbrev = _canonical(team_abbrev)
        if not abbrev:
            return []
        slots = self._slots(abbrev)
        out: list = []
        seen: set = set()
        for _rank in range(CURATED_DEPTH):
            for slot in CURATED_SLOTS:
                # Each spot takes its best player not already placed, so a
                # backup who is another spot's starter doesn't leave this
                # spot's bench empty.
                for player in slots.get(slot) or []:
                    if player["id"] in seen:
                        continue
                    seen.add(player["id"])
                    out.append({"id": player["id"], "name": player["name"],
                                "position": slot.upper()})
                    break
        # Grouped pg..c with the starter first in each -- the picker groups by
        # position, and a stable sort keeps the rank order inside each group.
        order = {s.upper(): i for i, s in enumerate(CURATED_SLOTS)}
        return sorted(out, key=lambda p: order.get(p["position"], 99))


_depthchart_cache = _DepthChart()


def curated_roster(team_abbrev: str) -> list:
    """The ten-man rotation -- starter and first backup at each of the five
    spots, from ESPN's depth chart. [] (never raises) when the depth chart is
    unavailable, so the picker falls through to the full roster."""
    try:
        return _depthchart_cache.curated(team_abbrev)
    except Exception:
        return []
