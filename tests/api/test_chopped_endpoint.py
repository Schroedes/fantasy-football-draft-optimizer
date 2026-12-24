"""`GET /api/leagues/{league_key}/chopped`, end to end with no network."""

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from ffdo.api.store import LeagueStore
from ffdo.ingest.client import V1

from tests.api.test_season_endpoint import _tracked

_URL = "/api/leagues/sleeper:L1:2026/chopped"
_SETTINGS = {"type": 3, "waiver_type": 2, "waiver_budget": 1000}
_N = 6   # teams still in; roster 7 has been cut


def _players():
    return {f"{pos}{i}": {"first_name": pos, "last_name": str(i), "position": pos,
                          "team": f"T{i}", "active": True}
            for i in range(1, _N + 1) for pos in ("QB", "RB", "WR")}


def _projections():
    # Team i's players are each projected for 50 + 10i yards.
    return [{"player_id": pid, "stats": {"rush_yd": 50.0 + 10 * int(pid[2:])}}
            for pid in _players()]


def _rosters():
    full = [{"roster_id": i, "owner_id": f"U{i}", "players": [f"{p}{i}" for p in ("QB", "RB", "WR")],
             "starters": [f"QB{i}", f"RB{i}", f"WR{i}", "0"], "settings": {"fpts": 500 + i}}
            for i in range(1, _N + 1)]
    return [*full, {"roster_id": 7, "owner_id": "U7", "players": None, "starters": None, "settings": {}}]


def _claims(spent):
    return [{"transaction_id": f"t{r}", "type": "waiver", "status": "complete", "adds": {"x": r},
             "roster_ids": [r], "settings": {"waiver_bid": bid}, "created": 1}
            for r, bid in spent.items()]


@pytest.fixture
def get(monkeypatch, tmp_path):
    def _get(*, state=None, spent=None, rosters=None, games=None, matchups=(), broken="nothing", **league):
        store = LeagueStore(tmp_path / "ffdo.db")
        store.upsert(_tracked(**{"raw_settings": _SETTINGS, "num_teams": 7, **league}))
        monkeypatch.setattr(app_mod, "_STORE", store)
        answers = {
            "/state/nfl": {"season": "2026", "season_type": "regular", "week": 5, **(state or {})},
            "/L1/rosters": _rosters() if rosters is None else rosters,
            "/L1/users": [{"user_id": f"U{i}", "display_name": f"Team {i}"} for i in range(1, 8)],
            "/players/nfl": _players(),
            "/projections/": _projections(),
            "/schedule/": games or [],
            "/matchups/": list(matchups),
            "/transactions/1": _claims(spent or {}),
            "/transactions/": [],
        }

        class _Client:
            def __init__(self, *a, **k): pass
            def close(self): pass
            def get_json(self, url, *a, **k):
                if broken in url:
                    raise RuntimeError("down")
                return next(v for k, v in answers.items() if k in url)

        monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _Client)
        return TestClient(create_app()).get(_URL)
    return _get


def test_risks_of_all_surviving_teams_add_up_to_100(get):
    body = get().json()
    assert body["status"] == "live" and body["you"] == "in"
    assert [t["roster_id"] for t in body["teams"]] == [1, 2, 3, 4, 5, 6]   # weakest first
    assert sum(t["risk_pct"] for t in body["teams"]) == 100
    assert sum(t["risk"] for t in body["teams"]) == pytest.approx(1, abs=0.001)
    assert body["teams"][0]["is_you"] and body["teams"][0]["projected"] == 18.0
    assert body["cut_teams"] == ["Team 7"]


def test_finished_games_decide_the_cut(get):
    games = [{"week": 5, "status": "complete", "home": f"T{i}", "away": f"T{i + 1}"} for i in (1, 3, 5)]
    matchups = [{"roster_id": i, "players_points": {f"QB{i}": 30.0 - i, f"RB{i}": 0.0, f"WR{i}": 1.0}}
                for i in range(1, 7)]
    body = get(games=games, matchups=matchups).json()
    assert {t["roster_id"]: t["risk_pct"] for t in body["teams"]} == {6: 100, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    assert body["teams"][0]["projected"] == 25.0


def test_warns_when_you_have_spent_least(get):
    spent = {1: 71, 2: 300, 3: 400, 4: 500, 5: 200, 6: 100}
    body = get(spent=spent).json()
    assert body["hoarding"] == {"spent": 71.0, "budget": 1000.0, "spent_more": 5, "others": 5}
    assert next(t for t in body["teams"] if t["roster_id"] == 4)["faab_left"] == 500.0
    assert get(spent={**spent, 1: 450}).json()["hoarding"] is None


def test_no_faab_in_a_waiver_priority_league(get):
    body = get(raw_settings={"type": 3, "waiver_type": 0, "waiver_budget": 100}).json()
    assert body["hoarding"] is None and body["faab_budget"] is None
    assert all(t["faab_left"] is None for t in body["teams"])


@pytest.mark.parametrize("broken", ["/transactions/", "/schedule/"])
def test_a_missing_extra_feed_does_not_hide_the_risks(get, broken):
    res = get(broken=broken)
    assert res.status_code == 200
    assert sum(t["risk_pct"] for t in res.json()["teams"]) == 100


def test_502_when_sleeper_is_down(get):
    assert get(broken="/rosters").status_code == 502


def test_after_you_are_cut_or_only_watching(get):
    assert get(roster_id=7).json()["you"] == "cut"
    assert get(roster_id=None).json()["you"] == "observer"


def test_no_risks_before_the_season_or_once_it_is_decided(get):
    before = get(state={"season_type": "pre"}).json()
    assert before["status"] == "not_started" and before["teams"][0]["risk"] is None
    last_one = get(rosters=[_rosters()[2], _rosters()[6]]).json()
    assert last_one["status"] == "finished" and last_one["teams"][0]["risk_pct"] is None
    assert get(state={"season": "2027", "week": 1}).json()["status"] == "finished"


@pytest.mark.parametrize("league", [{"raw_settings": {"type": 0}}, {"raw_settings": {}}])
def test_404_for_any_other_league(get, league):
    assert get(**league).status_code == 404
