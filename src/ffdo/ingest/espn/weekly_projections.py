"""Weekly projections from ESPN, for averaging with Sleeper's.

The feed is public, so no login cookie is sent and `EspnClient` is not used.
It covers quarterbacks, running backs, receivers and tight ends; kickers and
defenses stay on Sleeper.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from typing import Any

import httpx

from ffdo.domain.models import PlayerProfile, WeeklyProjection
from ffdo.ingest.espn import crosswalk
from ffdo.ingest.espn.client import BASE, _USER_AGENT

# ESPN's numeric stat ids, named as Sleeper names the same stats.
STAT_KEYS: dict[int, str] = {
    3: "pass_yd", 4: "pass_td", 19: "pass_2pt", 20: "pass_int",
    24: "rush_yd", 25: "rush_td", 26: "rush_2pt",
    42: "rec_yd", 43: "rec_td", 44: "rec_2pt", 53: "rec",
    72: "fum_lost", 212: "rush_fd", 213: "rec_fd",
}

_POSITIONS = frozenset({"QB", "RB", "WR", "TE"})

_WEEKS = range(1, 19)


def _filter(season: int) -> str:
    """What to send, as ESPN's filter header. Lineup slots 0, 2, 4 and 6 are QB,
    RB, WR and TE. Without a limit ESPN returns only its first 50 players.

    Whichever week it is asked for, ESPN sends every week of this season and
    last, projected and actual, unless told which stats to send: 25 MB."""
    return json.dumps({"players": {
        "filterSlotIds": {"value": [0, 2, 4, 6]},
        "limit": 1500,
        "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        # Season and week run together, such as 20267 for week 7 of 2026.
        "filterStatsForExternalIds": {"value": [int(f"{season}{week}") for week in _WEEKS]},
        "filterStatsForSourceIds": {"value": [1]},      # projections
        # Experts' rankings, a third of the answer. One week's is the least it sends.
        "filterRanksForScoringPeriodIds": {"value": [1]},
    }})


def fetch(
    season: int,
    *,
    deadline_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    """ESPN's `players` list with every week's projections, most owned first.

    Tries again only if the connection breaks partway, because the caller has
    Sleeper to fall back on. Raises `httpx.ReadTimeout` after
    `deadline_seconds` in total. httpx's own timeout covers each network wait
    separately, so the download runs in a thread that is only waited for that
    long.
    """
    url = (f"{BASE}/seasons/{season}/segments/0/leaguedefaults/3"
           "?view=kona_player_info")
    headers = {"User-Agent": _USER_AGENT, "X-Fantasy-Filter": _filter(season)}
    give_up_at = time.monotonic() + deadline_seconds
    too_slow = f"ESPN took more than {deadline_seconds}s to answer"
    outcome: dict[str, Any] = {}

    def _attempt() -> bytearray:
        body = bytearray()
        with httpx.Client(timeout=deadline_seconds, transport=transport) as client:
            with client.stream("GET", url, headers=headers) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    body += chunk
                    # Stops a download nobody is waiting for any more.
                    if time.monotonic() > give_up_at:
                        raise httpx.ReadTimeout(too_slow, request=response.request)
        return body

    def _download() -> None:
        try:
            try:
                outcome["body"] = _attempt()
            except (httpx.RemoteProtocolError, httpx.ReadError):
                outcome["body"] = _attempt()
        except BaseException as exc:    # raised again by the caller's thread
            outcome["error"] = exc

    download = threading.Thread(target=_download, daemon=True)
    download.start()
    download.join(deadline_seconds)
    if download.is_alive():
        raise httpx.ReadTimeout(too_slow)
    if "error" in outcome:
        raise outcome["error"]

    payload = json.loads(outcome["body"])
    players = payload.get("players") if isinstance(payload, dict) else None
    if not isinstance(players, list):
        raise RuntimeError("ESPN's weekly projections have no players list")
    return players


def _stats_by_week(rows: Any, season: int) -> dict[int, dict[str, float]]:
    """The stats in each week's projection row, for the weeks `rows` has one."""
    weeks: dict[int, dict[str, float]] = {}
    for row in rows if isinstance(rows, list) else []:
        if not (isinstance(row, dict)
                and row.get("statSourceId") == 1        # a projection
                and row.get("statSplitTypeId") == 1     # for a single week
                and row.get("seasonId") == season
                and row.get("scoringPeriodId") in _WEEKS
                and isinstance(row.get("stats"), dict)):
            continue
        stats = {key: float(row["stats"][str(stat_id)])
                 for stat_id, key in STAT_KEYS.items()
                 if isinstance(row["stats"].get(str(stat_id)), (int, float))}
        if stats:
            weeks.setdefault(row["scoringPeriodId"], stats)
    return weeks


def parse(
    raw: list[dict],
    season: int,
    *,
    espn_id_index: Mapping[str, str],
    profiles: Mapping[str, PlayerProfile],
) -> dict[int, dict[str, WeeklyProjection]]:
    """Projections from `fetch`'s players: week -> Sleeper id -> projection.
    Weeks and players without a readable projection are left out."""
    players = [entry["player"] for entry in raw
               if isinstance(entry, dict) and isinstance(entry.get("player"), dict)]
    weeks_by_espn_id = {
        str(player.get("id")): _stats_by_week(player.get("stats"), season)
        for player in players}
    pool = {
        espn_id: identity
        for espn_id, identity in crosswalk.parse_player_pool(players).items()
        if identity[1] in _POSITIONS}
    # Most of the pool is free agents nobody asked about, so a missing match
    # is not worth a warning each.
    matched = crosswalk.build(
        espn_id_index, profiles, pool, log_unmatched=False).espn_to_sleeper

    # One entry per player: the one Sleeper knows by ESPN id, else the most
    # owned (ESPN lists those first) of those matching by name. Entries with no
    # projection compete too, so a namesake's can't stand in for a player's own.
    known_ids = set(espn_id_index.values())
    espn_id_for: dict[str, str] = {}
    for espn_id in sorted(matched, key=lambda espn_id: espn_id not in known_ids):
        espn_id_for.setdefault(matched[espn_id], espn_id)

    projected: dict[int, dict[str, WeeklyProjection]] = {}
    for sleeper_id, espn_id in espn_id_for.items():
        for week, stats in weeks_by_espn_id.get(espn_id, {}).items():
            projected.setdefault(week, {})[sleeper_id] = WeeklyProjection(
                player_id=sleeper_id, season=season, week=week, stats=stats)
    return projected
