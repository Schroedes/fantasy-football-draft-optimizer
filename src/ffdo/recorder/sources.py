"""Fetches the public data worth recording and trims it to what analysis needs.

Nothing here is cookie-authenticated, and nothing is saved here. A source that
answers without usable data raises, so an empty answer is retried rather than
recorded as a snapshot.
"""

from __future__ import annotations

import json
import ssl
import time
from datetime import datetime, timezone
from functools import cache
from typing import Any
from uuid import uuid4

import httpx

from ffdo.ingest.client import PROJECTIONS, V1
from ffdo.ingest.espn.client import _USER_AGENT, BASE
from ffdo.ingest.http import get_json_with_retry

_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
_SLEEPER_QUERY = ("?season_type=regular&position[]=QB&position[]=RB"
                  "&position[]=WR&position[]=TE&position[]=DEF"
                  "&position[]=K")
_NO_ADP = 999  # the season feed sends this for "none", the weekly feed 1000
_OWNERSHIP = ("averageDraftPosition", "auctionValueAverage", "percentOwned", "percentStarted")


class EmptySourceError(RuntimeError):
    """A source answered, but with nothing worth recording."""


@cache
def _ssl_context() -> ssl.SSLContext:
    """The one httpx would make for each client, which costs far more than a request."""
    return httpx.create_ssl_context()


def fetch_json(url: str, headers: dict[str, str] | None = None) -> Any:
    with httpx.Client(timeout=30, verify=_ssl_context()) as client:
        return get_json_with_retry(client, url, headers=headers, max_attempts=3,
                                   sleep=time.sleep)


def _expect(value: Any, kind: type, what: str) -> Any:
    if not isinstance(value, kind):
        raise EmptySourceError(f"{what}: unexpected response shape")
    return value


# -- schedule ---------------------------------------------------------------

def nfl_state() -> dict:
    raw = _expect(fetch_json(f"{V1}/state/nfl"), dict, "NFL state")
    if raw.get("season") is None:
        raise EmptySourceError("NFL state: no season")
    return {
        "season": int(raw["season"]),
        "week": int(raw.get("week") or 0),
        "season_type": raw.get("season_type") or "regular",
        "season_start_date": raw.get("season_start_date"),
    }


def kickoffs(season: int, week: int) -> list[datetime]:
    """When games start, leaving out the placeholder times of undecided games."""
    url = f"{_SCOREBOARD}?seasontype=2&week={week}&dates={season}"
    raw = _expect(fetch_json(url), dict, "scoreboard")
    times = set()
    for event in _expect(raw.get("events"), list, "scoreboard"):
        competition = (event.get("competitions") or [{}])[0]
        if competition.get("timeValid") is False:
            continue
        times.add(datetime.fromisoformat(event["date"]).astimezone(timezone.utc))
    return sorted(times)


# -- Sleeper projections ----------------------------------------------------

def _numeric(stats: dict[str, Any]) -> dict[str, float]:
    # bool is a subclass of int; a JSON boolean is not a stat.
    return {key: value for key, value in stats.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)}


def _is_adp(key: str) -> bool:
    # Not a prefix test: the weekly feed has keys like pos_adp_dd_ppr.
    return "adp_" in key


def _sleeper(url: str, *, adp_counts: bool) -> dict:
    players, projected = [], False
    for row in _expect(fetch_json(url), list, "Sleeper projections"):
        if not isinstance(row, dict) or not row.get("player_id"):
            continue
        stats = {key: value for key, value in _numeric(row.get("stats") or {}).items()
                 if not (_is_adp(key) and value >= _NO_ADP)}
        has_adp = any(_is_adp(key) for key in stats)
        has_projection = any(key != "gp" and not _is_adp(key) for key in stats)
        if not (has_projection or (adp_counts and has_adp)):
            continue
        projected = projected or has_projection
        player = row.get("player") or {}
        name = f"{player.get('first_name') or ''} {player.get('last_name') or ''}".strip()
        players.append({
            "id": str(row["player_id"]), "name": name, "pos": player.get("position"),
            "team": row.get("team"), "opp": row.get("opponent"),
            "injury": player.get("injury_status"), "updated": row.get("last_modified"),
            "stats": stats,
        })
    if not projected:
        raise EmptySourceError("Sleeper published no projections")
    return {"players": players}


def sleeper_season(season: int) -> dict:
    return _sleeper(f"{PROJECTIONS}/{season}{_SLEEPER_QUERY}", adp_counts=True)


def sleeper_week(season: int, week: int) -> dict:
    return _sleeper(f"{PROJECTIONS}/{season}/{week}{_SLEEPER_QUERY}", adp_counts=False)


# -- ESPN projections -------------------------------------------------------

def _espn(season: int, week: int | None) -> dict:
    """The season's players, or one week's when `week` is given."""
    url = f"{BASE}/seasons/{season}/segments/0/leaguedefaults/3?view=kona_player_info"
    if week is None:
        external_id, split = season, 0
    else:
        url += f"&scoringPeriodId={week}"
        external_id, split = int(f"{season}{week}"), 1
    player_filter = {"players": {
        "filterSlotIds": {"value": [0, 2, 4, 6, 16, 17]},
        "limit": 2000,
        "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        "filterStatsForExternalIds": {"value": [external_id]},
    }}
    headers = {"User-Agent": _USER_AGENT, "X-Fantasy-Filter": json.dumps(player_filter)}
    raw = _expect(fetch_json(url, headers), dict, "ESPN projections")

    players, projected = [], False
    for entry in _expect(raw.get("players"), list, "ESPN projections"):
        if not isinstance(entry, dict):
            continue
        player = entry.get("player") or {}
        projection = next((
            stat for stat in player.get("stats") or []
            if stat.get("statSourceId") == 1 and stat.get("seasonId") == season
            and stat.get("statSplitTypeId") == split
            and (week is None or stat.get("scoringPeriodId") == week)
        ), None)
        ownership = player.get("ownership") or {}
        ownership = {key: ownership[key] for key in _OWNERSHIP if key in ownership}
        ranks = {
            rank_type: {"rank": rank.get("rank"), "auctionValue": rank.get("auctionValue")}
            for rank_type, rank in (player.get("draftRanksByRankType") or {}).items()
        }
        # ESPN reports an ADP of 0 for a player nobody drafts.
        on_market = (ownership.get("averageDraftPosition") or 0) > 0 or bool(ranks)
        if projection is None and not (week is None and on_market):
            continue
        projected = projected or projection is not None
        projection = projection or {}
        players.append({
            "id": entry.get("id"), "name": player.get("fullName"),
            "pos": player.get("defaultPositionId"), "pro_team": player.get("proTeamId"),
            "injury": player.get("injuryStatus"), "ownership": ownership, "ranks": ranks,
            "points": projection.get("appliedTotal"), "stats": projection.get("stats") or {},
        })
    if not projected:
        raise EmptySourceError("ESPN published no projections")
    return {"players": players}


def espn_season(season: int) -> dict:
    return _espn(season, None)


def espn_week(season: int, week: int) -> dict:
    return _espn(season, week)


# -- drafts and claims ------------------------------------------------------

def _uncached(url: str) -> str:
    # Sleeper's CDN caches for 30 s, longer than a live draft can wait.
    return f"{url}?_={uuid4().hex}"


def draft(draft_id: str) -> dict:
    """The draft object as Sleeper sent it, identities included."""
    raw = _expect(fetch_json(_uncached(f"{V1}/draft/{draft_id}")), dict, "draft")
    if "draft_id" not in raw:
        raise EmptySourceError("draft: no draft_id")
    return raw


def draft_picks(draft_id: str) -> list[dict]:
    url = _uncached(f"{V1}/draft/{draft_id}/picks")
    return _expect(fetch_json(url), list, "draft picks")


def claims(league_id: str, weeks: list[int]) -> dict:
    """Every waiver claim, losing bids included; the other transaction types are not bids."""
    result = {}
    for week in weeks:
        url = f"{V1}/league/{league_id}/transactions/{week}"
        result[str(week)] = [
            {
                "transaction_id": row.get("transaction_id"), "status": row.get("status"),
                "roster_ids": row.get("roster_ids"), "adds": row.get("adds"),
                "drops": row.get("drops"),
                "bid": (row.get("settings") or {}).get("waiver_bid"),
                "seq": (row.get("settings") or {}).get("seq"),
                "reason": (row.get("metadata") or {}).get("notes"),
                "created": row.get("created"), "status_updated": row.get("status_updated"),
            }
            for row in _expect(fetch_json(url), list, "transactions")
            if row.get("type") == "waiver"
        ]
    return {"weeks": result}
