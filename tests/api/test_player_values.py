"""`player_values.rest_of_season_values` passes `roster_value` the same
arguments for every screen."""

import copy
import json
import logging
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api import player_values as player_values_mod
from ffdo.api.app import create_app
from ffdo.api.store import LeagueStore
from ffdo.api.trade_ledger import TradeLedger
from ffdo.domain.constants import SEASON_LENGTH
from ffdo.domain.models import ProviderCredential, SeasonStatLine, WeeklyProjection
from ffdo.engine import power_ranking, ros_value, waiver_value
from ffdo.ingest import players as players_mod
from ffdo.ingest import projections as proj_mod
from ffdo.ingest.client import V1
from ffdo.ingest.sleeper.transactions import TradeTransaction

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


@pytest.mark.parametrize("fmt, season, season_stats, history", [
    ("redraft", 2026, None, None),
    ("redraft", 2026, _SEASON_STATS, None),
    # A 17-game season: the pace projection must not assume 18.
    ("redraft", 2023, None, None),
    ("dynasty", 2026, _SEASON_STATS, _HISTORY),
    # Past seasons couldn't be fetched.
    ("dynasty", 2026, None, None),
])
def test_matches_a_direct_roster_value_call(fmt, season, season_stats, history):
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
        later_seasons=player_values_mod._later_seasons(lg, profiles)
        if fmt == "dynasty" else None)
    assert set(result) == set(profiles)


@pytest.mark.parametrize("fmt, younger_is_worth_more", [("dynasty", True), ("redraft", False)])
def test_age_counts_only_in_dynasty_even_without_past_stats(fmt, younger_is_worth_more):
    profiles = players_mod.parse({
        pid: {"first_name": "W", "last_name": pid, "position": "WR",
              "age": age, "years_exp": age - 21, "active": True}
        for pid, age in (("young", 22), ("old", 30), ("next", 25))})
    season_proj, _adp = proj_mod.parse(
        [{"player_id": pid, "stats": {"rec": 90.0, "rec_yd": 1200.0}} for pid in profiles],
        2026, allow_contaminated=True)

    result = player_values_mod.rest_of_season_values(
        _tracked(fmt=fmt), season_proj=season_proj, profiles=profiles,
        actuals={"young": 90.0, "old": 90.0}, through_week=9)

    young, old = result["young"].vor, result["old"].vor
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


def _spy_on_vor(monkeypatch, module, name, *, valued_arg):
    """Collects every player's value from each call to `module.name`, which
    takes the valued players as positional argument `valued_arg`."""
    captured = []
    real = getattr(module, name)

    def _spy(*args, **kwargs):
        captured.append({pid: vp.vor for pid, vp in args[valued_arg].items()})
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, _spy)
    return captured


def test_a_player_has_the_same_value_on_every_screen(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_faab_tracked())
    monkeypatch.setattr(app_mod, "_STORE", store)
    resp = _faab_resp()
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", lambda *a, **k: _FaabClient(resp))

    captured = _spy_on_vor(monkeypatch, waiver_value, "recommend_adds", valued_arg=2)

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
    """Serves past seasons' stats, plus `weekly` as this season's stats for
    every week. Like the real client it can't be used once closed. `failing`
    is a URL fragment that acts as an outage. `broken` maps URL fragments to a
    bad answer: a body to return, or an error to raise. `resp` replaces the
    league's responses."""

    def __init__(self, calls, failing=None, weekly=None, broken=None, resp=None):
        super().__init__(resp or _base_resp())
        self._calls, self._failing, self._closed = calls, failing, False
        self._weekly, self._broken = weekly or {}, broken or {}

    def get_json(self, url, *a, **k):
        if self._closed:
            raise RuntimeError("client has been closed")
        self._calls.append(url)
        if self._failing and self._failing in url:
            raise RuntimeError("GET ... failed after 4 attempts")
        for fragment, answer in self._broken.items():
            if fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        if "/stats/nfl/regular/2026/" in url:
            return self._weekly
        if "/stats/nfl/regular/" in url:
            return _PAST_STATS
        return super().get_json(url, *a, **k)

    def close(self):
        self._closed = True


def _seed_dynasty(monkeypatch, tmp_path, provider, *, failing=None, weekly=None,
                  espn_league=_ESPN_TRADE_LEAGUE_RAW, broken=None, resp=None,
                  fmt="dynasty"):
    """A dynasty league on `provider`, or one of format `fmt`. Returns its base URL and the list
    that collects every Sleeper URL requested."""
    store = LeagueStore(tmp_path / "ffdo.db")
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_TRADE_LEDGER", TradeLedger(tmp_path / "ffdo.db"))
    calls: list[str] = []
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient",
                        lambda *a, **k: _DynastyClient(calls, failing, weekly, broken, resp))
    if provider == "sleeper":
        store.upsert(_tracked(fmt=fmt))
        return "/api/leagues/sleeper:L1:2026", calls
    store.upsert(_espn_trade_tracked(fmt=fmt))
    store.put_credential(ProviderCredential("espn", "{SWID}", "s2value", "{SWID}", "t"))
    FakeEspn, _espn_calls = _recording_espn_client({
        "seasons/2026/players": _ESPN_TRADE_PLAYER_POOL_RAW,
        "leagues/E1": espn_league,
    })
    monkeypatch.setattr("ffdo.ingest.espn.client.EspnClient", FakeEspn)
    return "/api/leagues/espn:E1:2026", calls


_EVALUATE = {"partner_roster_id": 2, "side_a": {"player_ids": ["p_rb"], "picks": []},
             "side_b": {"player_ids": [], "picks": []}}


_EVERY_SCREEN = pytest.mark.parametrize("provider, method, screen", [
    *[("sleeper", "GET", screen) for screen in (
        "season", "trade-builder", "trade-targets", "trades", "waivers", "home-summary")],
    ("sleeper", "POST", "trade/evaluate"),
    *[("espn", "GET", screen) for screen in (
        "season", "trade-builder", "waivers", "home-summary")],
    ("espn", "POST", "trade/evaluate"),
])


def _season_totals(calls):
    """The requested past-season stats URLs, without this season's weekly ones."""
    return sorted(c for c in calls
                  if "/stats/nfl/regular/" in c and "/regular/2026/" not in c)


@_EVERY_SCREEN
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
    assert _season_totals(calls) == _PAST_SEASONS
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
        captured.append(kwargs["history"])
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)

    with caplog.at_level(logging.WARNING, logger="ffdo.api"):
        res = TestClient(create_app()).get(f"{base}/{screen}")

    assert res.status_code == 200
    assert captured == [None]
    assert "past-season stats" in caplog.text


def _spy_on_actuals(monkeypatch):
    """Collects the points so far of every valuation."""
    captured = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        captured.append(dict(kwargs["actuals"]))
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)
    return captured


def _weekly_calls(calls):
    return [c for c in calls if "/stats/nfl/regular/2026/" in c]


def _espn_league(p_rb_rows, week=3):
    """The ESPN league during NFL week `week`, with `p_rb_rows` as p_rb's
    actual points: `(scoringPeriodId, appliedTotal)`, where period 0 is the
    season total. ESPN only sends weekly rows for this week and the last."""
    league = copy.deepcopy(_ESPN_TRADE_LEAGUE_RAW)
    league["scoringPeriodId"] = week
    league["status"]["currentMatchupPeriod"] = week
    player = league["teams"][0]["roster"]["entries"][1]["playerPoolEntry"]["player"]
    player["stats"] = [
        {"statSourceId": 0, "seasonId": season, "scoringPeriodId": period,
         "statSplitTypeId": 1 if period else 0, "appliedTotal": points}
        for season, period, points in (
            (2025, 0, 250.0), *((2026, *row) for row in p_rb_rows))]
    return league


# 33 points through week 2, which the scored stats below disagree with.
_ESPN_LEAGUE_WITH_POINTS = _espn_league([(3, 12.0), (2, 20.0), (0, 45.0)])
# p_rb2 is a free agent in the ESPN league and rostered in the Sleeper one.
_WEEKLY = {"p_rb": {"rush_yd": 100.0}, "p_rb2": {"rush_yd": 50.0}}


@_EVERY_SCREEN
def test_every_screen_counts_points_from_weekly_stats(
        monkeypatch, tmp_path, provider, method, screen):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, provider, weekly=_WEEKLY,
                                espn_league=_ESPN_LEAGUE_WITH_POINTS)
    captured = _spy_on_actuals(monkeypatch)

    res = TestClient(create_app()).request(
        method, f"{base}/{screen}", json=_EVALUATE if method == "POST" else None)

    assert res.status_code == 200
    [actuals] = captured
    # Sleeper is in week 10, the ESPN league in week 3.
    weeks = 9 if provider == "sleeper" else 2
    assert [c.split("/regular/")[1] for c in _weekly_calls(calls)] == [
        f"2026/{week}" for week in range(1, weeks + 1)]
    assert actuals["p_rb2"] == pytest.approx(5.0 * weeks)
    if provider == "espn":
        # ESPN's own number wins where there is one.
        assert actuals["p_rb"] == 33.0


def test_espn_rostered_player_and_free_agent_with_the_same_season_are_equal(
        monkeypatch, tmp_path):
    [rb_proj] = [p for p in _PROJ if p["player_id"] == "p_rb"]
    monkeypatch.setitem(_PAST_STATS, "p_twin", _PAST_STATS["p_rb"])
    resp = {**_base_resp(),
            f"{V1}/players/nfl": {
                **_PLAYERS, "p_twin": {**_PLAYERS["p_rb"], "last_name": "Twin"}},
            "/projections/": [*_PROJ, {**rb_proj, "player_id": "p_twin"}]}
    base, _calls = _seed_dynasty(
        monkeypatch, tmp_path, "espn", resp=resp,
        weekly=dict.fromkeys(("p_rb", "p_twin"), {"rush_yd": 100.0}),
        # 10 points a week, week 10 being in progress.
        espn_league=_espn_league([(10, 4.0), (9, 10.0), (0, 94.0)], week=10))
    all_points = _spy_on_actuals(monkeypatch)
    all_vor = _spy_on_vor(monkeypatch, waiver_value, "recommend_adds", valued_arg=2)

    assert TestClient(create_app()).get(f"{base}/waivers").status_code == 200

    [points], [vor] = all_points, all_vor
    assert points["p_rb"] == points["p_twin"] == 90.0
    assert vor["p_rb"] == vor["p_twin"] > 0


def test_an_espn_player_has_the_same_value_on_every_screen(monkeypatch, tmp_path):
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "espn", weekly=_WEEKLY,
                                 espn_league=_ESPN_LEAGUE_WITH_POINTS)
    on_waivers = _spy_on_vor(monkeypatch, waiver_value, "recommend_adds", valued_arg=2)
    # The home page shows no player values, only a rank made from them.
    on_home = _spy_on_vor(monkeypatch, power_ranking, "rank", valued_arg=1)
    client = TestClient(create_app())

    responses = {name: client.get(f"{base}/{name}")
                 for name in ("waivers", "home-summary", "trade-builder", "season")}
    assert {name: r.status_code for name, r in responses.items()} == dict.fromkeys(responses, 200)

    [vor] = on_waivers
    # The season page ranks too, after the home page.
    assert on_home[0] == vor
    shown = {pid: round(max(value, 0.0), 1) for pid, value in vor.items()}
    assert any(shown.values())
    season = {p["player_id"]: p["value"]
              for p in responses["season"].json()["your_roster"]["players"]}
    builder = {p["player_id"]: p["value"]
               for team in responses["trade-builder"].json()["teams"]
               for p in team["players"]}
    assert season == {pid: shown[pid] for pid in ("p_qb", "p_rb")}
    assert builder == {pid: shown[pid] for pid in ("p_qb", "p_rb", "p_wr")}


def test_espn_fantasy_playoffs_are_not_the_end_of_the_season(monkeypatch, tmp_path):
    """The league has 14 regular-season matchups."""
    base, calls = _seed_dynasty(
        monkeypatch, tmp_path, "espn", weekly=_WEEKLY,
        espn_league=_espn_league([(16, 8.0), (15, 11.0), (0, 208.0)], week=16))
    captured = _spy_on_actuals(monkeypatch)

    res = TestClient(create_app()).get(f"{base}/season")

    assert res.status_code == 200
    assert res.json()["nfl_week"] == {
        "season": 2026, "week": 16, "season_type": "regular", "complete": False,
        "values_through_week": 15}
    assert len(_weekly_calls(calls)) == 15
    assert captured[0]["p_rb"] == 200.0


def test_sleeper_points_cover_weeks_nobody_rostered_the_player(monkeypatch, tmp_path):
    """League points only know the weeks a player was on a roster. A player
    missing from the weekly stats keeps them."""
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper",
                                 weekly={"p_rb": {"rush_yd": 100.0}})
    league_points = {"p_rb": 10.0, "p_wr": 7.0}
    monkeypatch.setattr(
        "ffdo.ingest.actuals.points_so_far", lambda *a, **k: dict(league_points))
    captured = _spy_on_actuals(monkeypatch)

    assert TestClient(create_app()).get(f"{base}/season").status_code == 200

    assert captured == [{"p_rb": 90.0, "p_wr": 7.0}]


def test_no_weekly_stats_are_requested_before_the_season(monkeypatch, tmp_path):
    monkeypatch.setitem(_STATE, "season_type", "pre")
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", weekly=_WEEKLY)

    assert TestClient(create_app()).get(f"{base}/season").status_code == 200

    assert _weekly_calls(calls) == []


def test_leagues_share_weekly_stats_but_score_them_their_own_way(monkeypatch, tmp_path):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", weekly=_WEEKLY)
    app_mod._STORE.upsert(_tracked(
        fmt="dynasty", league_key="sleeper:L2:2026", provider_league_id="L2",
        scoring_settings={"rush_yd": 0.2}))
    captured = _spy_on_actuals(monkeypatch)
    client = TestClient(create_app())

    for url in (base, "/api/leagues/sleeper:L2:2026"):
        assert client.get(f"{url}/season").status_code == 200

    assert [actuals["p_rb"] for actuals in captured] == [90.0, 180.0]
    assert len(_weekly_calls(calls)) == 9


def test_trade_ledger_banks_the_leagues_own_points(monkeypatch, tmp_path):
    """The scorecard compares the ledger with league points, so the ledger
    must not record the all-player numbers values use."""
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", weekly=_WEEKLY)
    monkeypatch.setattr(
        "ffdo.ingest.actuals.points_so_far", lambda *a, **k: {"p_rb": 10.0})
    trade = TradeTransaction(transaction_id="T1", season=2026, week=3, roster_a_id=1, roster_b_id=2,
                  roster_a_gets=("p_rb2",), roster_b_gets=("p_rb",),
                  picks_to_a=[], picks_to_b=[], traded_at_ms=0)
    monkeypatch.setattr(
        "ffdo.ingest.sleeper.transactions.fetch_trades", lambda *a, **k: [trade])

    assert TestClient(create_app()).get(f"{base}/trades").status_code == 200

    [entry] = app_mod._TRADE_LEDGER.list_for_league("sleeper:L1:2026")
    assert entry.banked_a_at_trade == {"p_rb2": 0.0}
    assert entry.banked_b_at_trade == {"p_rb": 10.0}


def test_a_productive_free_agent_is_worth_more_than_an_idle_one(monkeypatch, tmp_path):
    free_agent = {"first_name": "Free", "position": "WR", "team": "EEE",
                  "age": 24, "years_exp": 2, "active": True}
    players = {**_PLAYERS, "p_hot": {**free_agent, "last_name": "Hot"},
               "p_idle": {**free_agent, "last_name": "Idle"}}
    projections = _PROJ + [
        {"player_id": pid, "last_modified": _PROJ[0]["last_modified"],
         "stats": {"rec": 90.0, "rec_yd": 1200.0}} for pid in ("p_hot", "p_idle")]
    resp = {**_base_resp(), f"{V1}/players/nfl": players, "/projections/": projections}
    base, _calls = _seed_dynasty(
        monkeypatch, tmp_path, "sleeper",
        weekly={"p_hot": {"rec": 8.0, "rec_yd": 150.0}}, resp=resp)
    captured = _spy_on_vor(monkeypatch, waiver_value, "recommend_adds", valued_arg=2)

    assert TestClient(create_app()).get(f"{base}/waivers").status_code == 200

    [vor] = captured
    assert vor["p_hot"] > vor["p_idle"]


def _clocked_caches(monkeypatch):
    """A clock for every cache the app creates, in seconds."""
    clock = [0.0]

    class _ClockedCache(app_mod._TTLCache):
        def __init__(self, ttl_seconds):
            super().__init__(ttl_seconds)
            self._now = lambda: clock[0]

    monkeypatch.setattr(app_mod, "_TTLCache", _ClockedCache)
    return clock


@_EVERY_SCREEN
def test_a_stats_outage_is_remembered_for_15_minutes(
        monkeypatch, tmp_path, caplog, provider, method, screen):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, provider,
                                failing="/stats/nfl/regular/")
    clock = _clocked_caches(monkeypatch)
    client = TestClient(create_app())

    def _load_page():
        calls.clear()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="ffdo.api"):
            res = client.request(
                method, f"{base}/{screen}", json=_EVALUATE if method == "POST" else None)
        assert res.status_code == 200
        return ([c.split("/regular/")[1] for c in calls if "/stats/nfl/regular/" in c],
                [r.getMessage() for r in caplog.records if "stats" in r.getMessage()])

    requested, warnings = _load_page()
    # The first failure ends each fetch.
    assert sorted(requested) == ["2021", "2026/1"]
    assert len(warnings) == 2

    clock[0] = 899.0
    assert _load_page() == ([], [])

    clock[0] = 901.0
    assert sorted(_load_page()[0]) == ["2021", "2026/1"]


_NOT_JSON = json.JSONDecodeError("Expecting value", "<html>", 0)


@pytest.mark.parametrize("broken", [
    {"/stats/nfl/regular/2026/3": None},
    {"/stats/nfl/regular/2026/3": []},
    {"/stats/nfl/regular/2026/1": _NOT_JSON},
    {"/stats/nfl/regular/2023": None},
    {"/stats/nfl/regular/2023": _NOT_JSON},
], ids=["null week", "list week", "non-JSON week", "null season", "non-JSON season"])
def test_a_malformed_stats_response_is_treated_as_an_outage(
        monkeypatch, tmp_path, caplog, broken):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", broken=broken)
    client = TestClient(create_app())

    with caplog.at_level(logging.WARNING, logger="ffdo.api"):
        assert client.get(f"{base}/season").status_code == 200
        calls.clear()
        assert client.get(f"{base}/season").status_code == 200

    assert not any("/stats/nfl/regular/" in c for c in calls)
    assert len([r for r in caplog.records if "stats" in r.getMessage()]) == 1


def test_weekly_stats_count_again_after_an_outage(monkeypatch, tmp_path):
    """Trade targets keeps league points for an hour. An outage must not be
    kept along with them."""
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper")
    outage = ["/stats/nfl/regular/2026/"]
    monkeypatch.setattr(
        "ffdo.ingest.client.SleeperClient",
        lambda *a, **k: _DynastyClient(calls, outage[0], _WEEKLY))
    clock = _clocked_caches(monkeypatch)
    captured = _spy_on_actuals(monkeypatch)
    client = TestClient(create_app())

    assert client.get(f"{base}/trade-targets").status_code == 200
    outage[0] = None
    clock[0] = 901.0
    assert client.get(f"{base}/trade-targets").status_code == 200

    assert [actuals.get("p_rb2") for actuals in captured] == [88.0 * 9, 45.0]


@pytest.mark.parametrize("feed, kept_for", [
    ("/stats/nfl/regular/2026/", 3600),
    ("/stats/nfl/regular/2023", 7 * 24 * 3600),
], ids=["this season", "a past season"])
def test_a_failed_refresh_keeps_the_last_copy(monkeypatch, tmp_path, caplog, feed, kept_for):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper")
    outage = [None]
    monkeypatch.setattr(
        "ffdo.ingest.client.SleeperClient",
        lambda *a, **k: _DynastyClient(calls, outage[0], _WEEKLY))
    clock = _clocked_caches(monkeypatch)
    inputs = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        inputs.append((dict(kwargs["actuals"]), kwargs["history"]))
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)
    client = TestClient(create_app())

    def _load_page(at):
        """Whether the page asked for `feed`, and how many warnings it logged."""
        clock[0] = at
        calls.clear()
        caplog.clear()
        assert client.get(f"{base}/season").status_code == 200
        return (any(feed in c for c in calls),
                len([r for r in caplog.records if "stats" in r.getMessage()]))

    assert _load_page(0.0) == (True, 0)
    outage[0] = feed
    expired = kept_for + 1.0
    assert _load_page(expired) == (True, 1)
    assert _load_page(expired + 899) == (False, 0)
    outage[0] = None
    assert _load_page(expired + 901) == (True, 0)

    assert inputs[0][0]["p_rb"] == 90.0
    assert inputs[0][1]["p_rb"]
    assert inputs == [inputs[0]] * 4


@pytest.mark.parametrize("answer", [None, {"error": "oops"}, [None], _NOT_JSON],
                         ids=["null", "object", "null row", "non-JSON"])
@pytest.mark.parametrize("provider", ["sleeper", "espn"])
@pytest.mark.parametrize("screen", ["lineup", "home-summary"])
def test_malformed_weekly_projections_502_when_espn_has_none_either(
        monkeypatch, tmp_path, screen, provider, answer):
    base, _calls = _seed_dynasty(
        monkeypatch, tmp_path, provider, broken={"/projections/nfl/2026/10": answer})

    assert TestClient(create_app()).get(f"{base}/{screen}").status_code == 502


def _spy_on_projections(monkeypatch):
    """Collects the `weekly` and `adp` of every valuation."""
    captured = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        captured.append((kwargs["weekly"], kwargs["adp"]))
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)
    return captured


def _projected_weeks(calls):
    return sorted(int(c.split("/2026/")[1].split("?")[0])
                  for c in calls
                  if "/projections/nfl/2026/" in c and "&_=" not in c)   # not the injury status


# The week the league is in: the fake Sleeper's is 10, the ESPN league's 3.
_COMING_WEEK = {"sleeper": 10, "espn": 3}


@_EVERY_SCREEN
def test_every_redraft_screen_uses_each_weeks_projections_and_adp(
        monkeypatch, tmp_path, provider, method, screen):
    resp = {**_base_resp(), "/projections/": [
        {**row, "stats": {**row["stats"], "adp_half_ppr": 12.0}} for row in _PROJ]}
    base, calls = _seed_dynasty(monkeypatch, tmp_path, provider, fmt="redraft", resp=resp)
    captured = _spy_on_projections(monkeypatch)

    res = TestClient(create_app()).request(
        method, f"{base}/{screen}", json=_EVALUATE if method == "POST" else None)

    assert res.status_code == 200
    [(weekly, adp)] = captured
    assert len(weekly) == _COMING_WEEK[provider]
    assert all("p_rb" in week for week in weekly)
    assert adp["p_rb"] == 12.0
    # Nothing past the coming week. (The ESPN home and waivers pages also look at
    # the lineup for the week Sleeper says it is, waivers with the week before.)
    assert set(range(1, _COMING_WEEK[provider] + 1)) <= set(_projected_weeks(calls)) <= {
        *range(1, _COMING_WEEK[provider] + 1), 9, 10}


def test_dynasty_values_fetch_no_weekly_projections(monkeypatch, tmp_path):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper")
    captured = _spy_on_projections(monkeypatch)

    assert TestClient(create_app()).get(f"{base}/season").status_code == 200

    assert captured == [(None, None)]
    assert _projected_weeks(calls) == []


@pytest.mark.parametrize("failing, missing", [
    ("/projections/nfl/2026/4?", [4]),
    ("/projections/nfl/2026/", list(range(1, 11))),
])
def test_weekly_projections_outage_still_loads_the_page(
        monkeypatch, tmp_path, caplog, failing, missing):
    base, calls = _seed_dynasty(
        monkeypatch, tmp_path, "sleeper", fmt="redraft", failing=failing)
    captured = _spy_on_projections(monkeypatch)
    client = TestClient(create_app())

    with caplog.at_level(logging.WARNING, logger="ffdo.api"):
        responses = [client.get(f"{base}/waivers") for _ in range(2)]

    assert [r.status_code for r in responses] == [200, 200]
    [(weekly, _adp), _second] = captured
    assert [week for week, known in enumerate(weekly, start=1) if known is None] == missing
    assert "weekly projections fetch failed" in caplog.text
    # The failure is remembered: the second page load doesn't wait for it.
    assert _projected_weeks(calls) == list(range(1, 11))


def test_a_finished_week_is_fetched_once_both_sources_have_answered(monkeypatch, tmp_path):
    base, calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", fmt="redraft")
    # ESPN has week 2 only; Sleeper has them all.
    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch", lambda season: [])
    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.parse", lambda raw, season, **_: {
        2: {"p_rb": WeeklyProjection("p_rb", season, 2, {"rush_yd": 60.0})}})
    clock = [1000.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: clock[0])
    client = TestClient(create_app())

    assert client.get(f"{base}/season").status_code == 200
    assert _projected_weeks(calls) == list(range(1, 11))

    calls.clear()
    clock[0] += 3600
    assert client.get(f"{base}/season").status_code == 200
    assert _projected_weeks(calls) == [1, *range(3, 11)]


def test_espn_is_asked_once_for_all_the_weeks_a_page_loads(monkeypatch, tmp_path):
    """Its answer has every week. The weeks are loaded side by side, so they
    must share the one request that is still running."""
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", fmt="redraft")
    asked = []

    def _slow(season):
        asked.append(season)
        time.sleep(0.1)
        raise httpx.ReadTimeout("ESPN took too long")

    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch", _slow)
    client = TestClient(create_app())

    assert [client.get(f"{base}/season").status_code for _ in range(2)] == [200, 200]
    assert asked == [2026]


def test_dynasty_values_know_how_many_games_a_player_missed(monkeypatch, tmp_path):
    # Nine scored weeks. p_rb was ruled out, so only his team has a line.
    # p_rb2 was available every week but stayed on the bench.
    weekly = {"BBB": {"gp": 1.0}, "CCC": {"gp": 1.0}, "DDD": {"gp": 1.0},
              "p_wr": {"gp": 1.0, "gms_active": 1.0, "rec_yd": 50.0},
              "p_rb2": {"gms_active": 1.0}}
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", weekly=weekly)
    captured = []
    real_roster_value = ros_value.roster_value

    def _spy(*args, **kwargs):
        captured.append(kwargs["games"])
        return real_roster_value(*args, **kwargs)

    monkeypatch.setattr(ros_value, "roster_value", _spy)
    assert TestClient(create_app()).get(f"{base}/trade-builder").status_code == 200
    [games] = captured
    assert (games["p_rb"], games["p_wr"]) == ((0, 9, 9), (9, 0, 0))
    assert games["p_rb2"] == (0, 9, 0)
    assert "p_qb" not in games     # nothing known about his team


def test_dynasty_values_survive_not_knowing_games_missed(monkeypatch, tmp_path):
    base, _calls = _seed_dynasty(monkeypatch, tmp_path, "sleeper", failing="/stats/nfl/regular/2026/")
    assert TestClient(create_app()).get(f"{base}/trade-builder").status_code == 200
