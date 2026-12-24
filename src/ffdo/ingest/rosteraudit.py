"""Dynasty market values from RosterAudit, built from real Sleeper trades.

Their terms (https://rosteraudit.com/terms/, read 2026-12-24) allow personal,
non-commercial use, and ask anyone who shows the values to credit and link to
them: `ATTRIBUTION` must stay on every screen that shows a market rank.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from ffdo.ingest.http import get_json_with_retry

BASE = "https://rosteraudit.com/wp-json/ra/v1"
ATTRIBUTION = {"label": "RosterAudit.com", "url": "https://rosteraudit.com"}

# They ask for a descriptive one, and block some default ones.
_HEADERS = {"User-Agent": "ffdo-draft-optimizer"}

# The feed lists about 900 players. Far fewer means something is wrong with it.
_MIN_PLAYERS = 200


@dataclass(frozen=True, slots=True)
class MarketFeed:
    """Values by lineup type: superflex and one quarterback."""
    superflex: Mapping[str, float]                          # Sleeper player id -> value
    one_qb: Mapping[str, float]
    superflex_picks: Mapping[tuple[int, int, str], float]   # (season, round, early/mid/late) -> value
    one_qb_picks: Mapping[tuple[int, int, str], float]


def parse(players: Mapping[str, Any], picks: Mapping[str, Any]) -> MarketFeed:
    # Besides the players, the feed has two attribution strings.
    rows = {pid: row for pid, row in players.items() if isinstance(row, Mapping)}
    if len(rows) < _MIN_PLAYERS:
        raise ValueError(f"RosterAudit sent only {len(rows)} players")

    def pick_values(column: str) -> dict[tuple[int, int, str], float]:
        return {(int(p["pick_season"]), int(p["pick_round"]), str(p["pick_slot"])): float(p[column])
                for p in picks["picks"]}

    return MarketFeed(
        superflex={pid: float(row["sf"]) for pid, row in rows.items()},
        one_qb={pid: float(row["1qb"]) for pid, row in rows.items()},
        superflex_picks=pick_values("val_sf"),
        one_qb_picks=pick_values("val_1qb"))


def fetch(*, te_premium: bool, transport: httpx.BaseTransport | None = None) -> MarketFeed:
    format_key = "sf_ppr_tep" if te_premium else "sf_ppr"
    with httpx.Client(timeout=15.0, transport=transport) as client:
        def get(path: str) -> Any:
            return get_json_with_retry(
                client, f"{BASE}/{path}", headers=_HEADERS, max_attempts=2, sleep=time.sleep)
        return parse(get(f"rankings/values?format_key={format_key}"), get("picks"))
