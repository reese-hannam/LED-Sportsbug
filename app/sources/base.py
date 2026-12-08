"""The seam between data sources and renderers.

Every sport normalizes into Game. Renderers only ever see this shape, so adding
NBA/NHL later means writing one source module and one renderer -- nothing else moves.
"""

import math
from dataclasses import dataclass, field

# (connect, read) seconds for every API call. Connect is kept short on purpose:
# a box on home Wi-Fi reaches the CDN in well under a second or not at all, and
# a long connect timeout is exactly what freezes the poll loop when the network
# is black-holed (router up, upstream down) rather than cleanly unreachable.
TIMEOUT = (4, 12)

# A source that keeps failing is retried less often, up to this many seconds
# apart. Short enough that a scoreboard catches up within a couple of minutes
# of the network coming back; long enough not to hammer an API that is down.
MAX_BACKOFF = 120.0

# Game lifecycle, normalized across sports.
PRE = "pre"
LIVE = "live"
FINAL = "final"


@dataclass
class Team:
    abbrev: str
    score: int = 0
    color: tuple = (255, 255, 255)
    name: str = ""
    record: str = ""


@dataclass
class Game:
    id: str
    sport: str
    away: Team
    home: Team
    state: str = PRE
    # Short period label the renderer can print as-is: "T7", "3RD", "F/10".
    period: str = ""
    # Human status for the control center list: "In Progress", "Final", "7:05 PM".
    status_detail: str = ""
    start_utc: str = ""
    # Sport-specific payload. MLB: balls/strikes/outs/bases/inning_state.
    # NFL: down/distance/possession/yardline/clock.
    detail: dict = field(default_factory=dict)

    @property
    def is_live(self) -> bool:
        return self.state == LIVE

    @property
    def matchup(self) -> str:
        return f"{self.away.abbrev} @ {self.home.abbrev}"


class Source:
    """Interface every sport source implements.

    fetch() RAISES when the API can't be read, rather than returning []: the
    poller keeps the last good slate on screen and reports the error, where an
    empty list would blank the panel and make every game "new" again.
    """

    sport = "unknown"
    # How often the orchestrator should poll this source, in seconds. The
    # poller re-reads this after every attempt, so _polled() can stretch it.
    poll_interval = 12.0
    _failures = 0

    def fetch(self) -> list[Game]:
        raise NotImplementedError

    def _polled(self, ok: bool) -> None:
        """Back off while the API keeps failing; snap back on the first success.

        One failure is a blip and retries at the normal rate. After that the
        interval doubles per failure up to MAX_BACKOFF. The exponent is capped
        so months of outage can't overflow it.
        """
        self._failures = 0 if ok else self._failures + 1
        base = type(self).poll_interval
        if self._failures < 2:
            self.poll_interval = base
        else:
            self.poll_interval = min(base * 2 ** min(self._failures - 1, 8),
                                     max(base, MAX_BACKOFF))


def get_json(session, url: str, params: dict | None = None, timeout=TIMEOUT) -> dict:
    """GET a JSON object, or raise requests.RequestException / ValueError.

    Every failure mode -- DNS, refused, timeout, 4xx/5xx, an HTML error page,
    a body that is JSON but not an object -- comes out as one of those two, so
    callers have exactly two exceptions to catch. (requests' JSONDecodeError
    is a ValueError.)
    """
    r = session.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        # ValueError, not TypeError: callers catch ValueError for bad JSON
        # already, and this is the same failure -- a body we can't use.
        raise ValueError(  # noqa: TRY004
            f"expected a JSON object from {url}, got {type(data).__name__}")
    return data


# What one malformed record can raise while being parsed. Caught per record,
# so a single odd entry costs that entry, not the whole slate.
PARSE_ERRORS = (KeyError, IndexError, TypeError, ValueError, AttributeError)


def parse_each(items, parse) -> list:
    """[parse(x) for x in items], skipping any item that doesn't parse.

    A TBD playoff slot, a half-populated exhibition or a field ESPN renamed on
    one event must not take every other game off the panel with it.
    """
    out = []
    for item in items if isinstance(items, list) else []:
        try:
            out.append(parse(item))
        except PARSE_ERRORS:
            continue
    return out


def to_int(value, default=0):
    """int() that never raises: feeds send scores as "24", 24, "", None or "--"."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return default


def trim_oldest(d: dict, cap: int) -> None:
    """Drop the oldest-inserted entries of `d` until it holds at most `cap`.

    The panel runs for months without a restart, so every per-game or per-key
    memory in a long-lived object needs a ceiling. Insertion order is age
    here, and the oldest entry is a game long since over.
    """
    while len(d) > cap:
        d.pop(next(iter(d)))


def sort_games(games: list[Game]) -> list[Game]:
    """Live first, then upcoming, then finals -- the order worth rotating through."""
    rank = {LIVE: 0, PRE: 1, FINAL: 2}
    return sorted(games, key=lambda g: (rank.get(g.state, 3), g.start_utc, g.id))


def parse_odds(comp: dict) -> tuple[str, str]:
    """(spread, over/under) for a competition, as short display strings.

    ESPN puts these on the scoreboard payload already -- `odds[0].details` is
    the line as a book would write it ("LAR -3.5", "PK"), and `overUnder` is
    the total. Nothing extra is fetched for this.

    Only meaningful before kickoff: the feed keeps serving the pre-game line
    once a game is underway, where it is stale trivia next to a live score, so
    the renderers only ask for it on a game that hasn't started.

    Both come back "" when absent, which is normal -- odds show up a few days
    out, and never for some games.
    """
    odds = comp.get("odds") or []
    if not isinstance(odds, list) or not odds or not isinstance(odds[0], dict):
        return ("", "")
    first = odds[0]

    spread = str(first.get("details") or "").strip().upper()

    total = first.get("overUnder")
    if isinstance(total, (int, float)) and math.isfinite(total):
        # 48.5 -> "48.5" but 48.0 -> "48": the trailing ".0" is noise on a
        # panel where every pixel of width is contested.
        total = f"{total:g}"
    else:
        total = ""

    return (spread, total)
