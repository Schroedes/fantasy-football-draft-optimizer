"""`player_values.rest_of_season_values` passes `roster_value` the same
arguments for every screen."""

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api import player_values as player_values_mod
from ffdo.api.app import create_app
from ffdo.api.store import LeagueStore
from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import SeasonStatLine
from ffdo.engine import ros_value, waiver_value
from ffdo.ingest import players as players_mod
from ffdo.ingest import projections as proj_mod

from tests.api.test_home_summary_endpoint import (
    _FAAB_PLAYERS, _FAAB_PROJ, _FaabClient, _faab_resp, _faab_tracked)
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
        lg, season_proj=season_proj, profiles=profiles,
        actuals=_ACTUALS, through_week=9, history=history)

    assert result == ros_value.roster_value(
        list(profiles), lg, resolved_format=fmt, season_proj=season_proj,
        profiles=profiles, actuals=_ACTUALS, weeks_played=9,
        season_weeks=SEASON_LENGTH.get(season, 18), history=history,
        age_curve=age_curve)
    assert set(result) == set(profiles)


def test_values_every_projected_player_that_has_a_profile():
    """Rostered by either team or by nobody: who is valued doesn't depend on
    the screen asking."""
    lg = _tracked()
    profiles = players_mod.parse({
        **_FAAB_PLAYERS,
        "p_unprojected": {"first_name": "No", "last_name": "Projection",
                          "position": "WR", "active": True},
        "p_retired": {"first_name": "Re", "last_name": "Tired",
                      "position": "WR", "active": False},
    })
    season_proj, _adp = proj_mod.parse(
        _FAAB_PROJ + [{"player_id": pid, "stats": {"rec_yd": 500.0}}
                      for pid in ("p_retired", "p_no_profile")],
        2026, allow_contaminated=True)

    result = player_values_mod.rest_of_season_values(
        lg, season_proj=season_proj, profiles=profiles,
        actuals=_ACTUALS, through_week=9)

    # p_qb/p_rb/p_wr are one team's, p_rb2 the other's, p_fa_wr is a free agent.
    assert set(result) == {"p_qb", "p_rb", "p_wr", "p_rb2", "p_fa_wr", "p_retired"}
    assert result["p_retired"].vor <= 0


def test_a_player_has_the_same_value_on_every_screen(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_faab_tracked())
    monkeypatch.setattr(app_mod, "_STORE", store)
    resp = _faab_resp()
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", lambda *a, **k: _FaabClient(resp))

    captured = []
    real_recommend_adds = waiver_value.recommend_adds

    def _spy(free_agent_ids, your_roster_ids, valued, *args, **kwargs):
        captured.append({pid: vp.vor for pid, vp in valued.items()})
        return real_recommend_adds(free_agent_ids, your_roster_ids, valued, *args, **kwargs)

    monkeypatch.setattr(waiver_value, "recommend_adds", _spy)

    client = TestClient(create_app())
    base = "/api/leagues/sleeper:L1:2026"
    responses = {name: client.get(f"{base}/{name}")
                 for name in ("waivers", "home-summary", "trade-builder", "season")}
    assert {name: r.status_code for name, r in responses.items()} == dict.fromkeys(responses, 200)

    waivers_vor, home_vor = captured
    assert waivers_vor == home_vor

    season = {p["player_id"]: p["value"]
              for p in responses["season"].json()["your_roster"]["players"]}
    builder = {p["player_id"]: p["value"]
               for team in responses["trade-builder"].json()["teams"]
               for p in team["players"]}
    assert season == {pid: builder[pid] for pid in season}
    assert builder == {pid: round(max(waivers_vor[pid], 0.0), 1) for pid in builder}


@pytest.mark.parametrize("season, weeks", [(2023, 17), (2024, 18), (2099, 18)])
def test_season_weeks(season, weeks):
    assert player_values_mod.season_weeks(season) == weeks
