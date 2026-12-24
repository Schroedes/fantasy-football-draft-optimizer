"""The league settings that are recorded and exported, all in one place.

Only what is listed here gets out: the app also stores names and user IDs with a
league. Picks and advice only make sense with the scoring and roster of their time.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from ffdo.domain.models import TrackedLeague
from ffdo.recorder.store import RecordingStore

# Named after the columns of the app's database.
LEAGUE_FIELDS = (
    "league_key", "provider", "season", "format", "format_override", "draft_type", "draft_id",
    "num_teams", "budget", "rounds", "roster_positions", "scoring_settings", "roster_id",
    "is_mock")


def league_settings(league: TrackedLeague) -> dict[str, Any]:
    return {name: getattr(league, "fmt" if name == "format" else name)
            for name in LEAGUE_FIELDS}


def save_league_settings(store: RecordingStore, leagues: Sequence[TrackedLeague],
                         now: datetime) -> None:
    """Save the settings of each league that changed since they were last recorded."""
    for league in leagues:
        store.save_change("league_settings", "app", league_settings(league),
                          season=league.season, league_key=league.league_key, at=now)
