"""The auction board with, without and with unreadable past auctions."""
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.ingest.client import PROJECTIONS, V1
from tests.api.test_app import _tracked

SLOTS = ["QB", "RB", "WR", "TE", "FLEX", "K", "BN"]
POSITIONS = ("RB", "WR", "QB", "WR", "RB", "TE")
AUGUST = int(datetime(2025, 8, 1, tzinfo=timezone.utc).timestamp() * 1000)


def _players():
    out = {f"P{i}": {"first_name": "Player", "last_name": str(i), "position": POSITIONS[i % 6],
                     "team": "AAA", "active": True} for i in range(60)}
    out["KICK"] = {"first_name": "Good", "last_name": "Kicker", "position": "K",
                   "team": "AAA", "active": True}
    return out


def _projections():
    """The best players by points have the worst ADP, so the two prices differ."""
    rows = [{"player_id": f"P{i}", "last_modified": AUGUST,
             "stats": {"rush_yd": 1000.0 + 20 * i, "adp_std": float(i + 1)}} for i in range(60)]
    return rows + [{"player_id": "KICK", "last_modified": AUGUST, "stats": {"rush_yd": 900.0}}]


def _responses(previous):
    league = {"season": "2025", "name": "Room", "status": "drafting", "draft_id": "D123",
              "settings": {"num_teams": 4}, "roster_positions": SLOTS,
              "scoring_settings": {"rush_yd": 0.1}}
    settings = {"teams": 4, "rounds": 7, "budget": 200}
    paid = [max(1, 100 - 6 * i) for i in range(28)]
    return {
        f"{V1}/league/L123": league | {"league_id": "L123", "previous_league_id": previous},
        f"{V1}/league/L123/rosters": [], f"{V1}/league/L123/users": [],
        f"{V1}/draft/D123": {"draft_id": "D123", "type": "auction", "status": "drafting",
                             "settings": settings},
        f"{V1}/draft/D123/picks": [],
        f"{V1}/league/OLD": league | {"league_id": "OLD", "season": "2024", "draft_id": "DOLD",
                                      "previous_league_id": None},
        f"{V1}/draft/DOLD": {"draft_id": "DOLD", "type": "auction", "status": "complete",
                             "settings": settings},
        f"{V1}/draft/DOLD/picks": [
            {"player_id": f"P{i}", "metadata": {"amount": str(p), "position": POSITIONS[i % 6]}}
            for i, p in enumerate(paid)],
        f"{V1}/players/nfl": _players(),
        f"{PROJECTIONS}/2025": _projections(), f"{PROJECTIONS}/2024": _projections(),
    }


@pytest.fixture
def board(monkeypatch):
    """Opens the board; `board.calls` lists the URLs asked of Sleeper."""
    app_mod._STORE.upsert(_tracked(num_teams=4))
    calls = []

    def _open(previous, down=None, times=1):
        responses = _responses(previous)

        class _Client:
            def __init__(self, *args, **kwargs):
                pass

            def get_json(self, url):
                url = url.split("?")[0]
                calls.append(url)
                if down and down in url:
                    raise httpx.ConnectError("down")
                return responses[url]

            def close(self):
                pass

        monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _Client)
        client = TestClient(app_mod.create_app())
        for _ in range(times):
            res = client.get("/api/leagues/sleeper:L123:2025/board")
            assert res.status_code == 200
        return res.json()

    _open.calls = calls
    return _open


def _by_id(body):
    return {p["player_id"]: p for p in body["players"]}


def test_prices_are_halfway_to_what_the_room_paid(board):
    before, after = board(None), board("OLD")
    assert after["room_seasons"] == [2024]
    old, new = _by_id(before), _by_id(after)
    for pid, row in new.items():
        assert row["our_price"] == old[pid]["baseline"]
        if pid != "KICK":
            assert row["baseline"] == pytest.approx(
                (row["our_price"] + row["room_price"]) / 2, abs=0.11)
    assert new["P0"]["baseline"] > old["P0"]["baseline"], "the room pays for ADP"
    assert new["KICK"]["room_price"] is None
    assert new["KICK"]["baseline"] == old["KICK"]["baseline"]


def test_the_bid_is_ten_percent_under_the_adjusted_price(board):
    for row in board("OLD")["players"]:
        assert row["bid"] <= 1 + 0.9 * (row["adjusted"] + 0.05 - 1)
        assert row["bid"] > 0.9 * (row["adjusted"] - 0.05 - 1)


def test_the_plan_uses_the_mixed_prices(board):
    body = board("OLD")
    rows = _by_id(body)
    for slot in body["optimal_plan"]["slots"]:
        assert slot["target_price"] == rows[slot["player_id"]]["adjusted"]


def test_a_first_season_league_shows_no_bids(board):
    body = board(None)
    assert "room_seasons" not in body
    assert not {"bid", "our_price", "room_price"} & set(body["players"][0])


def test_unreadable_history_leaves_the_board_as_it_was(board):
    assert board("OLD", down="/draft/DOLD") == board(None)


def test_history_is_read_once_not_on_every_poll(board):
    board("OLD", times=3)
    assert board.calls.count(f"{V1}/draft/DOLD/picks") == 1


def test_failed_history_is_not_retried_on_every_poll(board):
    board("OLD", down="/draft/DOLD", times=3)
    assert board.calls.count(f"{V1}/draft/DOLD") == 1
