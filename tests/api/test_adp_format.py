"""The snake board ranks opponents' likely picks by ADP, which must be the ADP
for the league's own format. Sleeper sends one column per format, and 999
means "no ADP in this format"."""

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from ffdo.domain.models import LeagueProfile, MarketADP
from ffdo.ingest import projections, snapshot
from ffdo.ingest.client import V1
from tests.api.test_app import (
    _BOARD_MOCK_DRAFT_RAW, _BOARD_PLAYERS_RAW, _BOARD_PROJECTIONS_RAW, _mock_tracked,
    _recording_client)

ONE_QB = ("QB", "RB", "WR", "FLEX", "BN")
ALL_FORMATS = {"ppr": 10.0, "half_ppr": 20.0, "std": 30.0, "2qb": 40.0}


def _league(rec, slots=ONE_QB):
    scoring = {"rush_yd": 0.1} if rec is None else {"rush_yd": 0.1, "rec": rec}
    return LeagueProfile(league_id="L", season=2026, num_teams=12, roster_positions=slots,
                         scoring_settings=scoring, budget=None)


def _means(adp, league):
    return app_mod._adp_means({"p": MarketADP(player_id="p", season=2026, adp=adp)}, league)


@pytest.mark.parametrize("rec, expected", [
    (1.0, 10.0), (0.5, 20.0), (0.0, 30.0), (None, 30.0),
    (0.75, 10.0), (0.25, 20.0),   # odd settings take the nearest format
])
def test_one_qb_league_uses_the_adp_for_its_reception_scoring(rec, expected):
    assert _means(ALL_FORMATS, _league(rec)) == {"p": expected}


@pytest.mark.parametrize("slots", [("QB", "RB", "SUPER_FLEX", "BN"), ("QB", "QB", "RB", "BN")])
def test_league_that_can_start_two_qbs_uses_two_qb_adp(slots):
    assert _means(ALL_FORMATS, _league(1.0, slots)) == {"p": 40.0}


@pytest.mark.parametrize("adp, league, expected", [
    ({"2qb": 999.0, "ppr": 10.0, "half_ppr": 20.0}, _league(1.0, ("QB", "SUPER_FLEX")), 10.0),
    ({"std": 999.0, "half_ppr": 20.0, "ppr": 10.0}, _league(0.0), 20.0),
    ({"std": 999.0, "half_ppr": 999.0, "ppr": 10.0}, _league(0.0), 10.0),
    ({"half_ppr": 20.0}, _league(1.0), 20.0),
])
def test_missing_format_falls_back_to_the_closest_one(adp, league, expected):
    assert _means(adp, league) == {"p": expected}


def test_player_with_no_adp_in_any_redraft_format_is_left_out():
    assert _means({"ppr": 999.0, "half_ppr": 999.0, "idp": 5.0}, _league(1.0)) == {}


def test_sleepers_real_feed_carries_every_format_the_app_asks_for():
    _proj, adp = projections.parse(snapshot.load("projections_2026"), 2026)
    for column in ALL_FORMATS:
        assert sum(a.adp.get(column, 999) < 999 for a in adp.values()) > 300, column


def test_snake_board_simulates_with_the_leagues_own_adp(monkeypatch):
    """Through the real endpoint: a full-PPR draft must hand the simulator
    full-PPR ADP, not half-PPR."""
    from ffdo.engine import market
    app_mod._STORE.upsert(_mock_tracked(draft_type="snake"))
    draft = {**_BOARD_MOCK_DRAFT_RAW, "type": "snake",
             "metadata": {**_BOARD_MOCK_DRAFT_RAW["metadata"], "scoring_type": "ppr"}}
    row = _BOARD_PROJECTIONS_RAW[0]
    FakeClient, _ = _recording_client({
        f"{V1}/draft/D999/picks": [],
        f"{V1}/draft/D999": draft,
        f"{V1}/players/nfl": _BOARD_PLAYERS_RAW,
        "/projections/": [{**row, "stats": {**row["stats"], "adp_ppr": 10.0,
                                             "adp_half_ppr": 20.0}}],
    })
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", FakeClient)
    seen = []
    real = market.simulate_survival
    monkeypatch.setattr(market, "simulate_survival",
                        lambda adp, *a, **k: seen.append(dict(adp)) or real(adp, *a, **k))

    res = TestClient(create_app()).get("/api/leagues/sleeper-mock:D999:2026/board")

    assert res.status_code == 200
    assert seen == [{"P1": 10.0}]
