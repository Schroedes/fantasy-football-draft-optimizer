"""The one place every screen gets player values from."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import (
    GamesSoFar, PlayerProfile, SeasonProjection, SeasonStatLine, TrackedLeague, ValuedPlayer,
    WeeklyProjection,
)
from ffdo.engine import ros_value as ros_value_mod
from ffdo.ingest.sleeper import player_history as player_history_mod


def season_weeks(season: int) -> int:
    """Regular-season length. The NFL moved 17 -> 18 games in 2024, so a
    pace projection must normalize against the right number or every
    season before 2024 reads ~6% high."""
    return SEASON_LENGTH.get(season, 18)


def rest_of_season_values(
    lg: TrackedLeague,
    *,
    season_proj: Mapping[str, SeasonProjection],
    profiles: Mapping[str, PlayerProfile],
    actuals: Mapping[str, float],
    through_week: int,
    season_stats: Mapping[int, Mapping[str, SeasonStatLine]] | None = None,
    weekly: Sequence[Mapping[str, WeeklyProjection] | None] | None = None,
    adp: Mapping[str, float] | None = None,
    games: Mapping[str, GamesSoFar] | None = None,
) -> dict[str, ValuedPlayer]:
    """Value over replacement in league `lg`, after `through_week` scored
    weeks, for every player in `season_proj` who has a profile. Replacement
    level depends on who is in the pool, so it is always the whole league and
    its free agents: a player is worth the same on every screen.

    In dynasty the age curve always applies, and injury history too when the
    caller has past seasons' stats in `season_stats`, keyed by season. `games`
    is each player's (played, missed) this season, so that missing some doesn't
    look like playing badly.
    The other formats use `weekly` (projections for each week up to the coming
    one) and `adp` instead; see `ros_value.roster_value`."""
    age_curve, history = None, None
    if lg.resolved_format == "dynasty":
        age_curve = DYNASTY_AGE_CURVE
        if season_stats is not None:
            history = player_history_mod.history_for(season_proj, season_stats)
    # Looked up on the module at call time, so tests can monkeypatch it.
    return ros_value_mod.roster_value(
        season_proj, lg,
        resolved_format=lg.resolved_format,
        season_proj=season_proj,
        profiles=profiles,
        actuals=actuals,
        weeks_played=through_week,
        season_weeks=season_weeks(lg.season),
        history=history,
        age_curve=age_curve,
        weekly=weekly,
        adp=adp,
        games=games)
