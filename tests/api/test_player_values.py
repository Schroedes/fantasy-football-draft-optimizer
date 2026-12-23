"""`player_values.rest_of_season_values` passes `roster_value` the same
arguments for every screen."""

import logging

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api import player_values as player_values_mod
from ffdo.api.app import create_app
from ffdo.api.store import LeagueStore
from ffdo.api.trade_ledger import TradeLedger
from ffdo.domain.constants import DYNASTY_AGE_CURVE, SEASON_LENGTH
from ffdo.domain.models import ProviderCredential, SeasonStatLine
from ffdo.engine import ros_value, waiver_value
from ffdo.ingest import players as players_mod
from ffdo.ingest import projections as proj_mod
from ffdo.ingest.client import V1

from tests.api.test_app import _recording_espn_client
from tests.api.test_home_summary_endpoint import (
    _FAAB_PLAYERS, _FAAB_PROJ, _FaabClient, _FakeClient, _base_resp,
    _faab_resp, _faab_tracked)
from tests.api.test_season_endpoint import _PLAYERS, _PROJ, _STATE, _tracked
from tests.api.test_trade_endpoints import (
    _ESPN_TRADE_LEAGUE_RAW, _ESPN_TRADE_PLAYER_POOL_RAW, _espn_trade_tracked)

_ACTUALS = {"p_qb": 150.0, "p_rb": 90.0, "p_wr": 120.0, "p_rb2": 88.0}
_SEASON_STATS = {2025: {
    "p_rb2": SeasonStatLine(player_id="p_rb2", season=2025, games_played=10,
                            season_length=18, stats={"rush_yd": 700.0, "rush_td": 4.0}),
    "p_unprojected": SeasonStatLine(player_id="p_unprojected", season=2025,
                                    games_played=16, season_length=18, stats={}),
}}
# The same stats as `roster_value` wants them: by player, projected players only.
_HISTORY = {"p_qb": [], "p_rb": [], "p_wr": [], "p_rb2": [_SEASON_STATS[2025]["p_rb2"]]}


@pytest.mark.parametrize("fmt, season, season_stats, history, age_curve", [
    ("redraft", 2026, None, None, None),
    ("redraft", 2026, _SEASON_STATS, None, None),
    # A 17-game season: the pace projection must not assume 18.
    ("redraft", 2023, None, None, None),
    ("dynasty", 2026, _SEASON_STATS, _HISTORY, DYNASTY_AGE_CURVE),
    # Past seasons couldn't be fetched: age still applies.
    ("dynasty", 2026, None, None, DYNASTY_AGE_CURVE),
])
def test_matches_a_direct_roster_value_call(fmt, season, season_stats, history, age_curve):
    lg = _tracked(fmt=fmt, season=season)
    profiles = players_mod.parse(_PLAYERS)
    season_proj, _adp = proj_mod.parse(_PROJ, season, allow_contaminated=True)

    result = player_values_mod.rest_of_season_values(
        lg, season_proj=season_proj, profiles=profiles,
        actuals=_ACTUALS, through_week=9, season_stats=season_stats)

    assert result == ros_value.roster_value(
        list(profiles), lg, resolved_format=fmt, season_proj=season_proj,
        profiles=profiles, actuals=_ACTUALS, weeks_played=9,
        season_weeks=SEASON_LENGTH.get(season, 18), history=history,
        age_curve=age_curve)
    assert set(result) == set(profiles)


@pytest.mark.parametrize("fmt, younger_is_worth_more", [("dynasty", True), ("redraft", False)])
def test_age_counts_only_in_dynasty_even_without_past_stats(fmt, younger_is_worth_more):
    profiles = players_mod.parse({
        pid: {"first_name": "W", "last_name": pid, "position": "WR",
              "age": age, "active": True}
        for pid, age in (("young", 22), ("old", 30))})
    season_proj, _adp = proj_mod.parse(
        [{"player_id": pid, "stats": {"rec": 90.0, "rec_yd": 1200.0}} for pid in profiles],
        2026, allow_contaminated=True)

    result = player_values_mod.rest_of_season_values(
        _tracked(fmt=fmt), season_proj=season_proj, profiles=profiles,
        actuals={"young": 90.0, "old": 90.0}, through_week=9)

    young, old = result["young"].adjusted_points, result["old"].adjusted_points
    assert young > old if younger_is_worth_more else young == old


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


_PAST_STATS = {"p_rb": {"gp": 6, "rush_yd": 500.0}, "p_rb2": {"gp": 16, "rush_yd": 900.0}}
_PAST_SEASONS = [f"{V1}/stats/nfl/regular/{season}" for season in range(2021, 2026)]


class _DynastyClient(_FakeClient):
    """Serves past seasons' stats, and like the real client can't be used
    once closed. `failing` is a URL fragment that acts as an outage."""

    def __init__(self, calls, failing=None):
        super().__init__(_base_resp())
        self._calls, self._failing, self._closed = calls, failing, False

    def get_json(self, url, *a, **k):
        if self._closed:
            raise RuntimeError("client has been closed")
        self._calls.append(url)
        if self._failing and self._failing in url:
            raise RuntimeError("GET ... failed after 4 attempts")
        if "/stats/nfl/regular/" in url:
            return _PAST_STATS
        return super().get_json(url, *a, **k)

    def close(self):
        self._closed = True


def _seed_dynasty(monkeypatch, tmp_path, provider, *, failing=None):
    """A dynasty league on `provider`. Returns its base URL and the list
    that collects every Sleeper URL requested."""
    store = LeagueStore(tmp_path / "ffdo.db")
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_TRADE_LEDGER", TradeLedger(tmp_path / "ffdo.db"))
    calls: list[str] = []
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient",
                        lambda *a, **k: _DynastyClient(calls, failing))
    if provider == "sleeper":
        store.upsert(_tracked(fmt="dynasty"))
        return "/api/leagues/sleeper:L1:2026", calls
    store.upsert(_espn_trade_tracked(fmt="dynasty"))
    store.put_credential(ProviderCredential("espn", "{SWID}", "s2value", "{SWID}", "t"))
    FakeEspn, _espn_calls = _recording_espn_client({
        "seasons/2026/players": _ESPN_TRADE_PLAYER_POOL_RAW,
        "leagues/E1": _ESPN_TRADE_LEAGUE_RAW,
    })
    monkeypatch.setattr("ffdo.ingest.espn.client.EspnClient", FakeEspn)
    return "/api/leagues/espn:E1:2026", calls


_EVALUATE = {"partner_roster_id": 2, "side_a": {"player_ids": ["p_rb"], "picks": []},
             "side_b": {"player_ids": [], "picks": []}}


@pytest.mark.parametrize("provider, method, screen", [
    *[("sleeper", "GET", screen) for screen in (
        "season", "trade-builder", "trade-targets", "trades", "waivers", "home-summary")],
    ("sleeper", "POST", "trade/evaluate"),
    *[("espn", "GET", screen) for screen in (
        "season", "trade-builder", "waivers", "home-summary")],
    ("espn", "POST", "trade/evaluate"),
])
def test_every_dynasty_screen_values_with_past_seasons(
        monkeypatch, tmp_path, provider, method, screen):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, provider)
    histories = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        histories.append(kwargs["history"])
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)

    res = TestClient(create_app()).request(
        method, f"{base}/{screen}", json=_EVALUATE if method == "POST" else None)

    assert res.status_code == 200
    assert sorted(c for c in calls if "/stats/nfl/regular/" in c) == _PAST_SEASONS
    [history] = histories
    assert [line.games_played for line in history["p_rb"]] == [6] * len(_PAST_SEASONS)


@pytest.mark.parametrize("failing", [
    "/stats/nfl/regular/",
    # One season down: partial history would be missing data nobody sees.
    "/stats/nfl/regular/2023",
])
@pytest.mark.parametrize("screen", ["trade-builder", "waivers", "home-summary", "season"])
def test_past_stats_outage_still_loads_the_page_using_age(
        monkeypatch, tmp_path, caplog, screen, failing):
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", failing=failing)
    captured = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        captured.append((kwargs["history"], kwargs["age_curve"]))
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)

    with caplog.at_level(logging.WARNING, logger="ffdo.api"):
        res = TestClient(create_app()).get(f"{base}/{screen}")

    assert res.status_code == 200
    assert captured == [(None, DYNASTY_AGE_CURVE)]
    assert "past-season stats" in caplog.text
