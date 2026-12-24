"""Market ranks in dynasty trade suggestions. RosterAudit is "down" unless a
test says otherwise (tests/api/conftest.py)."""

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from ffdo.ingest.client import V1
from ffdo.ingest.rosteraudit import MarketFeed
from tests.api.test_season_endpoint import _PLAYERS, _PROJ, _STATE, _USERS, _tracked

_BASE = "/api/leagues/sleeper:L1:2026"
_RECORD = {"wins": 5, "losses": 4, "fpts": 1200, "fpts_against": 1200}
# You have the running back we value less.
_ROSTERS = [
    {"roster_id": 1, "owner_id": "U1", "players": ["p_rb2", "p_qb"], "starters": [], "settings": _RECORD},
    {"roster_id": 2, "owner_id": "U2", "players": ["p_rb", "p_wr"], "starters": [], "settings": _RECORD},
]
_BODY = {"partner_roster_id": 2, "side_a": {"player_ids": [], "picks": []},
         "side_b": {"player_ids": [], "picks": []}}
_SOURCE = {"label": "RosterAudit.com", "url": "https://rosteraudit.com"}


@pytest.fixture
def client(monkeypatch):
    responses = {
        f"{V1}/state/nfl": _STATE, f"{V1}/league/L1/rosters": _ROSTERS,
        f"{V1}/league/L1/users": _USERS, f"{V1}/league/L1/traded_picks": [],
        f"{V1}/players/nfl": {**_PLAYERS, "p_lb": {
            "first_name": "L", "last_name": "B", "position": "LB", "active": True}},
        "/projections/": _PROJ,
    }

    class _FakeClient:
        def __init__(self, *a, **k): pass
        def get_json(self, url, *a, **k):
            return next((v for key, v in responses.items() if key in url),
                        [] if "/matchups/" in url else {})
        def close(self): pass

    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _FakeClient)
    client = TestClient(create_app())
    client.responses = responses
    return client


def _track(**over):
    app_mod._STORE.upsert(_tracked(**{"fmt": "dynasty", **over}))


def _market_up(monkeypatch):
    """A linebacker on top, then your back just above theirs. In superflex the
    order is the other way round."""
    asked = []

    def fetch(*, te_premium):
        asked.append(te_premium)
        return MarketFeed(
            superflex={"p_lb": 99.0, "p_rb": 60.0, "p_rb2": 50.0},
            one_qb={"p_lb": 99.0, "p_rb2": 60.0, "p_rb": 50.0, "p_qb": 5.0},
            superflex_picks={}, one_qb_picks={(2027, 1, "early"): 55.0})
    monkeypatch.setattr("ffdo.ingest.rosteraudit.fetch", fetch)
    return asked


def test_a_dynasty_suggestion_shows_both_ranks_and_credits_the_source(client, monkeypatch):
    _market_up(monkeypatch)
    _track()
    for res in (client.get(f"{_BASE}/trade-targets"),
                client.post(f"{_BASE}/trade/suggestions", json=_BODY)):
        body = res.json()
        assert body["market"] == {"available": True, "source": _SOURCE}
        [s] = body["suggestions"]
        [get], [give] = s["target_players"], s["offer_players"]
        assert (get["player_id"], get["our_rank"], get["market_rank"]) == ("p_rb", 1, 2)
        assert (give["player_id"], give["market_rank"]) == ("p_rb2", 1)   # the linebacker doesn't count
        assert give["our_rank"] > get["our_rank"]
        assert s["offer_market_rank"] == 1


def test_win_now_says_what_a_trade_costs_later(client, monkeypatch):
    _market_up(monkeypatch)
    players = {**_PLAYERS, "p_rb": {**_PLAYERS["p_rb"], "age": 27},
                    "p_rb2": {**_PLAYERS["p_rb2"], "age": 26}}
    monkeypatch.setitem(client.responses, f"{V1}/players/nfl", players)
    _track()
    [s] = client.get(f"{_BASE}/trade-targets?goal=now").json()["suggestions"]
    assert (s["target_players"][0]["age"], s["offer_players"][0]["age"]) == (27, 26)
    [usual] = client.get(f"{_BASE}/trade-targets").json()["suggestions"]
    # The same trade: its long-term change is the gain shown without the switch.
    assert s["long_term_change"] == pytest.approx(usual["net_value_gain"], abs=0.1)
    assert s["net_value_gain"] != usual["net_value_gain"]
    assert "long_term_change" not in usual


def test_an_unknown_goal_is_refused(client):
    _track()
    assert client.get(f"{_BASE}/trade-targets?goal=later").status_code == 422


def test_a_superflex_league_uses_superflex_prices(client, monkeypatch):
    _market_up(monkeypatch)
    _track(roster_positions=("QB", "RB", "WR", "SUPER_FLEX", "BN", "BN"))
    # There the market already ranks their back higher, so they would say no.
    assert client.get(f"{_BASE}/trade-targets").json()["suggestions"] == []


@pytest.mark.parametrize("bonus, te_premium", [(None, False), (0.0, False), (0.5, True), (1.0, True)])
def test_a_tight_end_premium_league_uses_that_list(client, monkeypatch, bonus, te_premium):
    asked = _market_up(monkeypatch)
    scoring = dict(_tracked().scoring_settings)
    if bonus is not None:
        scoring["bonus_rec_te"] = bonus
    _track(scoring_settings=scoring)
    client.get(f"{_BASE}/trade-targets")
    assert asked == [te_premium]


def test_the_trade_machine_shows_market_ranks(client, monkeypatch):
    _market_up(monkeypatch)
    _track()
    body = client.get(f"{_BASE}/trade-builder").json()
    assert body["market"]["available"]
    ranks = {p["player_id"]: p["market_rank"] for t in body["teams"] for p in t["players"]}
    assert ranks == {"p_rb2": 1, "p_rb": 2, "p_qb": 3, "p_wr": None}
    picks = {(p["season"], p["round"], p["projected_slot"]): p["market_rank"]
             for t in body["teams"] for p in t["picks"]}
    assert picks[(2027, 1, 1)] == 2      # 55, between the two backs
    assert picks[(2028, 1, None)] is None


def test_the_home_card_counts_what_the_targets_tab_shows(client, monkeypatch):
    _market_up(monkeypatch)
    _track()
    assert client.get(f"{_BASE}/home-summary").json()["flags"]["trade_targets"] == 1


def test_without_market_prices_dynasty_gets_no_suggestions_and_says_so(client):
    _track()
    assert client.get(f"{_BASE}/trade-targets").json() == {
        "suggestions": [], "market": {"available": False, "source": _SOURCE}}
    builder = client.get(f"{_BASE}/trade-builder").json()
    assert builder["market"]["available"] is False
    assert all("market_rank" not in p for t in builder["teams"] for p in t["players"])
    assert "trade_targets" not in client.get(f"{_BASE}/home-summary").json()["flags"]


@pytest.mark.parametrize("fmt", ["redraft", "keeper"])
def test_other_formats_never_ask_for_market_prices(client, monkeypatch, fmt):
    asked = _market_up(monkeypatch)
    _track(fmt=fmt)
    assert client.get(f"{_BASE}/trade-targets").json() == {"suggestions": []}
    assert "market" not in client.get(f"{_BASE}/trade-builder").json()
    assert asked == []
