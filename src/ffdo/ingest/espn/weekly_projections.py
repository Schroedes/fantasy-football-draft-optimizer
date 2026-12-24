"""This week's projections from ESPN, for averaging with Sleeper's.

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

# Lineup slots 0, 2, 4 and 6 are QB, RB, WR and TE. Without a filter ESPN
# returns only its first 50 players.
_FILTER = json.dumps({"players": {
    "filterSlotIds": {"value": [0, 2, 4, 6]},
    "limit": 1500,
    "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
}})


def fetch(
    season: int,
    week: int,
    *,
    deadline_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    """ESPN's `players` list for one week, most owned first.

    One attempt, no retries: the caller has Sleeper to fall back on. Raises
    `httpx.ReadTimeout` after `deadline_seconds` in total. httpx's own timeout
    covers each network wait separately, so the download runs in a thread
    that is only waited for that long.
    """
    url = (f"{BASE}/seasons/{season}/segments/0/leaguedefaults/3"
           f"?scoringPeriodId={week}&view=kona_player_info")
    headers = {"User-Agent": _USER_AGENT, "X-Fantasy-Filter": _FILTER}
    give_up_at = time.monotonic() + deadline_seconds
    too_slow = f"ESPN took more than {deadline_seconds}s to answer"
    outcome: dict[str, Any] = {}

    def _download() -> None:
        try:
            body = bytearray()
            with httpx.Client(timeout=deadline_seconds, transport=transport) as client:
                with client.stream("GET", url, headers=headers) as response:
                    response.raise_for_status()
                    for chunk in response.iter_bytes():
                        body += chunk
                        # Stops a download nobody is waiting for any more.
                        if time.monotonic() > give_up_at:
                            raise httpx.ReadTimeout(too_slow, request=response.request)
            outcome["body"] = body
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


def _week_stats(rows: Any, season: int, week: int) -> dict[str, float]:
    """The stats in this week's projection row, if `rows` has one."""
    for row in rows if isinstance(rows, list) else []:
        if not (isinstance(row, dict)
                and row.get("statSourceId") == 1        # a projection
                and row.get("statSplitTypeId") == 1     # for a single week
                and row.get("seasonId") == season
                and row.get("scoringPeriodId") == week):
            continue
        stats = row.get("stats")
        if not isinstance(stats, dict):
            return {}
        return {key: float(stats[str(stat_id)])
                for stat_id, key in STAT_KEYS.items()
                if isinstance(stats.get(str(stat_id)), (int, float))}
    return {}


def parse(
    raw: list[dict],
    season: int,
    week: int,
    *,
    espn_id_index: Mapping[str, str],
    profiles: Mapping[str, PlayerProfile],
) -> dict[str, WeeklyProjection]:
    """Projections from `fetch`'s players, keyed by Sleeper id. Players
    without a readable projection for this week are left out."""
    players = [entry["player"] for entry in raw
               if isinstance(entry, dict) and isinstance(entry.get("player"), dict)]
    stats_by_espn_id = {
        str(player.get("id")): stats for player in players
        if (stats := _week_stats(player.get("stats"), season, week))}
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

    return {
        sleeper_id: WeeklyProjection(
            player_id=sleeper_id, season=season, week=week,
            stats=stats_by_espn_id[espn_id])
        for sleeper_id, espn_id in espn_id_for.items()
        if espn_id in stats_by_espn_id}
