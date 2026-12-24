"""This week's official injury reports, from nflverse's public file.

Sleeper says a player is questionable but not whether he practiced, which
tells more about whether he will play. The file has a row per player on a
team's report: how he practiced last, and his game status once the team has
announced it, two days before the game.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping
from typing import Final

import httpx

from ffdo.domain.models import PlayerProfile, PracticeReport
from ffdo.ingest.espn.crosswalk import normalize_name

_URL = ("https://github.com/nflverse/nflverse-data/releases/download/"
        "injuries/injuries_{}.csv")
_TEAMS: Final[dict[str, str]] = {"LA": "LAR"}   # nflverse -> Sleeper
_PRACTICE: Final[dict[str, str]] = {
    "Did Not Participate In Practice": "none",
    "Limited Participation in Practice": "limited",
    "Full Participation in Practice": "full",
}


def _key(name: str, position: str | None, team: str | None) -> tuple:
    return normalize_name(name), position, team


def fetch(season: int) -> str:
    res = httpx.get(_URL.format(season), follow_redirects=True, timeout=10.0)
    res.raise_for_status()
    return res.text


def parse(
    text: str, week: int, profiles: Mapping[str, PlayerProfile],
) -> dict[str, PracticeReport]:
    """Matched by name, position and team: the file carries no Sleeper id, and
    Sleeper's list has the NFL's own id for few players."""
    ids = {_key(p.full_name, p.position, p.team): pid
           for pid, p in profiles.items() if p.team}
    found = {}
    for row in csv.DictReader(io.StringIO(text)):
        if row["week"] != str(week) or row["game_type"] != "REG":
            continue
        team = _TEAMS.get(row["team"], row["team"])
        pid = ids.get(_key(row["full_name"], row["position"], team))
        if pid is not None:
            found[pid] = PracticeReport(
                practice=_PRACTICE.get(row["practice_status"].strip()),
                game_status=row["report_status"].strip() or None)
    return found
