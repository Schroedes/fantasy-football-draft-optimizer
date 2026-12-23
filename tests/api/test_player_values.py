"""`player_values.rest_of_season_values` passes `roster_value` the same
arguments for every screen."""

import pytest

from ffdo.api import player_values as player_values_mod
from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import SeasonStatLine
from ffdo.engine import ros_value
from ffdo.ingest import players as players_mod
from ffdo.ingest import projections as proj_mod

from tests.api.test_season_endpoint import _PLAYERS, _PROJ, _tracked

_ACTUALS = {"p_qb": 150.0, "p_rb": 90.0, "p_wr": 120.0, "p_rb2": 88.0}
_HISTORY = {"p_rb2": [SeasonStatLine(
    player_id="p_rb2", season=2025, games_played=10, season_length=18,
    stats={"rush_yd": 700.0, "rush_td": 4.0})]}


@pytest.mark.parametrize("fmt, season, history, age_curve", [
    ("redraft", 2026, None, None),
    # A 17-game season: the pace projection must not assume 18.
    ("redraft", 2023, None, None),
    ("dynasty", 2026, _HISTORY, DYNASTY_AGE_CURVE),
    ("dynasty", 2026, None, None),
])
def test_matches_a_direct_roster_value_call(fmt, season, history, age_curve):
    lg = _tracked(fmt=fmt, season=season)
    profiles = players_mod.parse(_PLAYERS)
    season_proj, _adp = proj_mod.parse(_PROJ, season, allow_contaminated=True)

    result = player_values_mod.rest_of_season_values(
        lg, iter(profiles), season_proj=season_proj, profiles=profiles,
        actuals=_ACTUALS, through_week=9, history=history)

    assert result == ros_value.roster_value(
        list(profiles), lg, resolved_format=fmt, season_proj=season_proj,
        profiles=profiles, actuals=_ACTUALS, weeks_played=9,
        season_weeks=SEASON_LENGTH.get(season, 18), history=history,
        age_curve=age_curve)
    assert set(result) == set(profiles)


@pytest.mark.parametrize("season, weeks", [(2023, 17), (2024, 18), (2099, 18)])
def test_season_weeks(season, weeks):
    assert player_values_mod.season_weeks(season) == weeks
