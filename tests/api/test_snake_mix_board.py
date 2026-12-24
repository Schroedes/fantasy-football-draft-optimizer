"""The "Room ADP mix" switch on the snake board, through the real endpoint."""
from datetime import datetime, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.engine import market, snake_mix
from ffdo.ingest.client import PROJECTIONS, V1
from tests.api.test_app import _recording_client, _tracked

SLOTS = ["QB", "RB", "WR", "TE", "FLEX", "BN", "BN"]
POSITIONS = ("RB", "WR", "QB", "WR", "RB", "TE")
AUGUST = int(datetime(2025, 8, 1, tzinfo=timezone.utc).timestamp() * 1000)
PLAYER_FIELDS = {"player_id", "name", "position", "team", "age", "vor", "tier", "survival",
                 "lineup_value", "drafted"}
MIX_FIELDS = {"adp", "our_value", "room_value", "mix_value", "score"}


@pytest.fixture
def board(monkeypatch):
    """Opens the board of a 4-team draft in which you (team 1) picked first."""
    app_mod._STORE.upsert(_tracked(num_teams=4, draft_type="snake", roster_id=1))
    # Opens with the same random draws each time, so that two boards compare.
    monkeypatch.setattr(market.np.random, "default_rng",
                        lambda seed=0, real=np.random.default_rng: real(seed))

    def get(query="", with_adp=True, kind="snake"):
        players = {f"P{i}": {"first_name": "Player", "last_name": str(i), "team": "AAA",
                             "position": POSITIONS[i % 6], "active": True} for i in range(60)}
        rows = [{"player_id": f"P{i}", "last_modified": AUGUST,
                 "stats": {"rush_yd": 3000.0 - 40 * i}
                 | ({"adp_std": float(1 + i ^ 1)} if with_adp else {})} for i in range(60)]
        client, _ = _recording_client({
            f"{V1}/league/L123/rosters": [], f"{V1}/league/L123/users": [],
            f"{V1}/league/L123": {
                "league_id": "L123", "season": "2025", "name": "Room", "status": "drafting",
                "draft_id": "D123", "settings": {"num_teams": 4}, "roster_positions": SLOTS,
                "scoring_settings": {"rush_yd": 0.1}},
            f"{V1}/draft/D123/picks": [{"pick_no": 1, "round": 1, "draft_slot": 1,
                                        "roster_id": 1, "player_id": "P0"}],
            f"{V1}/draft/D123": {"draft_id": "D123", "type": kind, "status": "drafting",
                                 "settings": {"teams": 4, "rounds": 7, "budget": 200}},
            f"{V1}/players/nfl": players, f"{PROJECTIONS}/2025": rows})
        monkeypatch.setattr("ffdo.ingest.client.SleeperClient", client)
        res = TestClient(app_mod.create_app()).get(f"/api/leagues/sleeper:L123:2025/board{query}")
        assert res.status_code == 200, res.text
        return res.json()

    return get


def test_the_switch_is_off_unless_asked_for(board, monkeypatch):
    monkeypatch.setattr(snake_mix, "build", lambda *a, **k: pytest.fail("the mix was computed"))
    usual = board()
    assert usual == board("?room_mix=false")
    assert "room_mix" not in usual
    assert set(usual["players"][0]) == PLAYER_FIELDS


def test_with_the_switch_on_players_have_a_score_and_both_values(board):
    mixed = board("?room_mix=true")
    assert mixed["room_mix"] is True
    assert set(mixed["players"][0]) == PLAYER_FIELDS | MIX_FIELDS
    by_id = {p["player_id"]: p for p in mixed["players"]}
    assert by_id["P0"]["score"] is None  # drafted
    p1 = by_id["P1"]
    assert p1["adp"] == 1 + 1 ^ 1
    assert p1["mix_value"] == pytest.approx((p1["our_value"] + p1["room_value"]) / 2, abs=0.1)
    assert [p["pick_no"] for p in mixed["snake_plan"]["picks"]] == [8, 9, 16, 17, 24, 25]


def test_the_switch_leaves_values_rosters_and_grades_alone(board):
    usual, mixed = board(), board("?room_mix=true")
    for key in ("rosters", "history", "picks_made", "draft_status"):
        assert mixed[key] == usual[key]
    same = ("player_id", "vor", "tier", "lineup_value", "drafted")
    assert [[p[k] for k in same] for p in mixed["players"]] == [
        [p[k] for k in same] for p in usual["players"]]


def test_the_ledgers_survival_means_the_same_with_the_switch_on(board):
    """It is compared across drafts, so it stays "one full round from now"."""
    board()
    usual = dict(app_mod._DRAFT_SURVIVAL_CACHE.pop("D123"))
    board("?room_mix=true")
    assert app_mod._DRAFT_SURVIVAL_CACHE["D123"] == usual


def test_without_adp_the_board_stays_as_it_is_and_says_so(board):
    mixed = board("?room_mix=true", with_adp=False)
    assert mixed.pop("room_mix") is False
    assert mixed == board(with_adp=False)


def test_an_auction_ignores_the_switch(board):
    assert board("?room_mix=true", kind="auction") == board(kind="auction")
