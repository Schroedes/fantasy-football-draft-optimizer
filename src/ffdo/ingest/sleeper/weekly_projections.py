"""This week's projected points per player, from Sleeper's weekly
projections feed. Unlike `ingest/projections.py`'s season-total feed, a
single week's projection is meant to be refined right up to kickoff -- a
Tuesday projection being less accurate than Sunday morning's is the
projection doing its job, not corruption -- so there is no
ContaminatedProjectionError-style guard here."""

from __future__ import annotations

from collections import Counter
from typing import Any, NamedTuple
from uuid import uuid4

from ffdo.domain.models import WeeklyProjection
from ffdo.ingest.client import PROJECTIONS, SleeperClient


# A team has at least 14 projected players in a normal week. Below this, it is
# the feed that is missing something, not the player.
_MIN_TEAMMATES = 8


class PlayerNews(NamedTuple):
    injuries: dict[str, str | None]   # everyone's injury status, None if he has none
    unprojected: frozenset[str]       # players left out while their team is projected


def _is_projected(row: dict[str, Any]) -> bool:
    """Whether there is more than draft positions, which even a player who
    won't be on the field keeps."""
    return any(key != "gp" and "adp_" not in key and isinstance(value, (int, float))
               for key, value in (row.get("stats") or {}).items())


def _url(season: int, week: int) -> str:
    return (f"{PROJECTIONS}/{season}/{week}"
            "?season_type=regular&position[]=QB&position[]=RB"
            "&position[]=WR&position[]=TE&position[]=DEF"
            "&position[]=K")


def _rows(sleeper: SleeperClient, url: str) -> list[dict[str, Any]]:
    raw = sleeper.get_json(url)
    if not isinstance(raw, list):
        raise RuntimeError("Sleeper's weekly projections are not a list")
    return raw


def fetch_news(sleeper: SleeperClient, season: int, week: int) -> PlayerNews:
    """Who is hurt, and who isn't expected to play, right now.

    The feed attaches the player to his projection, and lists players it has no
    projection for too. The full player list says the same but may only be
    fetched once a day. The extra parameter gets past Sleeper's CDN, which
    otherwise answers with a copy up to ten minutes old.
    """
    rows = [row for row in _rows(sleeper, f"{_url(season, week)}&_={uuid4().hex}")
            if row.get("player_id") and isinstance(row.get("player"), dict)]
    projected = Counter(row["player"].get("team") for row in rows if _is_projected(row))
    return PlayerNews(
        injuries={str(row["player_id"]): row["player"].get("injury_status") or None
                  for row in rows},
        unprojected=frozenset(
            str(row["player_id"]) for row in rows
            if not _is_projected(row)
            and projected[row["player"].get("team")] >= _MIN_TEAMMATES))


def fetch(sleeper: SleeperClient, season: int, week: int) -> dict[str, WeeklyProjection]:
    raw = _rows(sleeper, _url(season, week))

    out: dict[str, WeeklyProjection] = {}
    for row in raw:
        player_id = row.get("player_id")
        stats = row.get("stats") or {}
        if not player_id or not stats:
            continue
        # bool is a subclass of int; excluded so a JSON boolean stat value
        # is dropped rather than silently coerced to 1.0/0.0 (mirrors
        # ffdo.ingest.projections.parse).
        numeric = {k: float(v) for k, v in stats.items()
                  if isinstance(v, (int, float)) and not isinstance(v, bool)}
        # A row with nothing but `gp` carries no scoring signal -- same
        # "not actually projected" filter ingest/projections.py applies.
        if not (numeric.keys() - {"gp"}):
            continue
        out[str(player_id)] = WeeklyProjection(
            player_id=str(player_id), season=season, week=week, stats=numeric)
    return out
