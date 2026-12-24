"""The one place every screen gets player values from."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache

from ffdo.domain.constants import SEASON_LENGTH
from ffdo.domain.models import (
    GamesSoFar, PlayerProfile, SeasonProjection, SeasonStatLine, TrackedLeague, ValuedPlayer,
    WeeklyProjection,
)
from ffdo.engine import ros_value as ros_value_mod
from ffdo.engine.dynasty_model import DynastyModel
from ffdo.engine.dynasty_value import Goal
from ffdo.ingest import nfl_history
from ffdo.ingest.sleeper import player_history as player_history_mod


def season_weeks(season: int) -> int:
    """Regular-season length. The NFL moved 17 -> 18 games in 2024, so a
    pace projection must normalize against the right number or every
    season before 2024 reads ~6% high."""
    return SEASON_LENGTH.get(season, 18)


@lru_cache(maxsize=32)
def _dynasty_model(
    scoring: tuple[tuple[str, float], ...], starters: tuple[tuple[str, int], ...],
) -> DynastyModel:
    """Learning takes about a fifth of a second, so it is kept."""
    return DynastyModel(nfl_history.seasons(), dict(scoring), dict(starters))


def _later_seasons(
    lg: TrackedLeague, profiles: Mapping[str, PlayerProfile],
) -> ros_value_mod.LaterSeasons:
    def forecast(starters, players, history):
        model = _dynasty_model(
            tuple(sorted(lg.scoring_settings.items())), tuple(sorted(starters.items())))
        return model.outlook(players, profiles, nfl_history.players(), history, lg.season)
    return forecast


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
    goal: Goal = "years",
) -> dict[str, ValuedPlayer]:
    """Value over replacement in league `lg`, after `through_week` scored
    weeks, for every player in `season_proj` who has a profile. Replacement
    level depends on who is in the pool, so it is always the whole league and
    its free agents: a player is worth the same on every screen.

    In dynasty a value covers this season and the next five, which the dynasty
    model forecasts under the league's own scoring, or with `goal` "now" only
    the coming season's worth of games. `season_stats`, keyed by season, stands
    in for players who were hurt before they were projected, and `games` keeps
    missed games from looking like bad ones.
    The other formats use `weekly` (projections for each week up to the coming
    one) and `adp` instead; see `ros_value.roster_value`."""
    history = None
    is_dynasty = lg.resolved_format == "dynasty"
    if is_dynasty and season_stats is not None:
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
        weekly=weekly,
        adp=adp,
        games=games,
        goal=goal,
        later_seasons=_later_seasons(lg, profiles) if is_dynasty else None)
