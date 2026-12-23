"""The one place every screen gets player values from."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import (
    PlayerProfile, SeasonProjection, SeasonStatLine, TrackedLeague, ValuedPlayer,
)
from ffdo.engine import ros_value as ros_value_mod


def rest_of_season_values(
    lg: TrackedLeague,
    player_ids: Iterable[str],
    *,
    season_proj: Mapping[str, SeasonProjection],
    profiles: Mapping[str, PlayerProfile],
    actuals: Mapping[str, float],
    through_week: int,
    history: Mapping[str, Sequence[SeasonStatLine]] | None = None,
) -> dict[str, ValuedPlayer]:
    """Value over replacement for `player_ids` in league `lg`, after
    `through_week` scored weeks. The age curve applies only when the caller
    supplies `history`."""
    # Looked up on the module at call time, so tests can monkeypatch it.
    return ros_value_mod.roster_value(
        player_ids, lg,
        resolved_format=lg.resolved_format,
        season_proj=season_proj,
        profiles=profiles,
        actuals=actuals,
        weeks_played=through_week,
        season_weeks=SEASON_LENGTH.get(lg.season, 18),
        history=history,
        age_curve=DYNASTY_AGE_CURVE if history is not None else None)
