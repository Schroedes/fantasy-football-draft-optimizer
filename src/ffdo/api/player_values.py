"""The one place every screen gets player values from."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import (
    PlayerProfile, SeasonProjection, SeasonStatLine, TrackedLeague, ValuedPlayer,
)
from ffdo.engine import ros_value as ros_value_mod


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
    history: Mapping[str, Sequence[SeasonStatLine]] | None = None,
) -> dict[str, ValuedPlayer]:
    """Value over replacement in league `lg`, after `through_week` scored
    weeks, for every player in `season_proj` who has a profile. Replacement
    level depends on who is in the pool, so it is always the whole league and
    its free agents: a player is worth the same on every screen. The age
    curve applies only when the caller supplies `history`."""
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
        age_curve=DYNASTY_AGE_CURVE if history is not None else None)
