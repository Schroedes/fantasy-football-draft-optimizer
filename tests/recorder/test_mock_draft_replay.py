"""The recorder's acceptance check: a mock draft, read back from the download alone.

Everything between the network and the zip is real: the app and its board, the
hook, the recorder's command line and the export. Only the answers of Sleeper
and ESPN are made up, around the projections saved on a real draft day.
"""

from __future__ import annotations

import threading
import zipfile
from datetime import datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.domain.models import ProviderCredential
from ffdo.ingest import snapshot
from ffdo.recorder import __main__ as cli
from ffdo.recorder import sources, web
from ffdo.recorder.drafts import BidWatcher, auctions
from ffdo.recorder.store import RecordingStore

from .test_drafts import _stored_text
from .test_runner import _league
from .test_sources import _espn_entry, _espn_stat
from .test_web import _no_threads_left, _recorder_threads, _wait_until  # noqa: F401 (a fixture)

T0 = datetime(2026, 8, 25, 1, 0, tzinfo=timezone.utc)  # the evening of August 24 in the US
DRAFT_ID = "800000000000000001"
KEY = f"sleeper-mock:{DRAFT_ID}:2026"
DRAFT_DAY = f"draft:{DRAFT_ID}:2026-08-24"

USER_IDS = [f"90000000000000000{slot}" for slot in range(1, 5)]  # by draft slot; you are first
TEAM_NAMES = [f"Invented Team {slot}" for slot in range(1, 5)]
LEAGUE_NAME, USERNAME = "Invented Mock League", "invented_username"
ESPN_S2, SWID = "invented-espn-s2", "{11111111-2222-3333-4444-555555555555}"
IDENTITIES = [*USER_IDS, *TEAM_NAMES, LEAGUE_NAME, USERNAME, ESPN_S2, SWID, SWID.strip("{}")]

# Everything a board holds. If the app adds a field, a test below fails: check that
# the field names no user, team or league, then add it here, or drop it in save_board.
_NOT_SAVED = {"rosters", "history"}  # but for which of the rosters is yours
_EITHER_BOARD = {"format", "draft_status", "picks_made", "players", "is_mock"}
SNAKE_BOARD = _EITHER_BOARD | {"cost_of_waiting", "snake_plan"}
AUCTION_BOARD = _EITHER_BOARD | {"live_nomination", "inflation", "budget", "optimal_plan"}


@pytest.fixture(scope="module")
def players():
    return snapshot.load("players_nfl")


@pytest.fixture(scope="module")
def projections():
    return snapshot.load("projections_2026")


@pytest.fixture(scope="module")
def by_adp(projections):
    """Player IDs, the first to go in a draft first."""
    return [row["player_id"] for row in
            sorted(projections, key=lambda row: row["stats"].get("adp_half_ppr", 999))]


class MockDraft:
    """An invented 4-team Sleeper mock draft, and everything else the network serves."""

    def __init__(self, draft_type, settings, players, projections):
        self.type, self.settings = draft_type, {"teams": 4, **settings}
        self.status = "drafting"
        self.picks: list[dict] = []
        self.nomination: dict = {}
        self.watched = 0  # how often a bid watcher has asked for the draft
        self._players, self._projections = players, projections

    def pick(self, player_id, slot, amount=None):
        number = len(self.picks) + 1
        # A new list, because the recorder's threads may be reading the old one.
        self.picks = [*self.picks, {
            "draft_id": DRAFT_ID, "pick_no": number, "round": (number - 1) // 4 + 1,
            "draft_slot": slot, "roster_id": None, "player_id": player_id, "is_keeper": None,
            "picked_by": USER_IDS[slot - 1],
            "metadata": {"team_name": TEAM_NAMES[slot - 1]}
            | ({} if amount is None else {"amount": str(amount)}),
        }]

    def answer(self, url, headers=None):
        """What the network would answer. Both the app and the recorder ask here."""
        path = urlsplit(url).path
        if path == f"/v1/draft/{DRAFT_ID}":
            draft = self._draft()
            if threading.current_thread().name == "recorder-bids":
                self.watched += 1
            return draft
        if path == f"/v1/draft/{DRAFT_ID}/picks":
            return self.picks
        if path == "/v1/players/nfl":
            return self._players
        if path == "/projections/nfl/2026":
            return self._projections
        if path == "/v1/state/nfl":
            return {"season": "2026", "week": 0, "season_type": "pre",
                    "season_start_date": "2026-09-09"}
        if path.endswith("/seasons/2026/segments/0/leaguedefaults/3"):
            return {"players": [_espn_entry(
                9001, stats=[_espn_stat(301.5, week=0, split=0)],
                ownership={"averageDraftPosition": 3.4, "auctionValueAverage": 55.5},
                ranks={"PPR": {"rank": 2, "auctionValue": 57}})]}
        raise AssertionError(f"unexpected fetch: {path}")

    def _draft(self):
        return {
            "draft_id": DRAFT_ID, "league_id": None, "type": self.type, "status": self.status,
            "season": "2026", "start_time": 1787619600000, "last_picked": 1787619900000,
            "settings": self.settings, "creators": [USER_IDS[0]],
            "draft_order": {user_id: slot for slot, user_id in enumerate(USER_IDS, 1)},
            "slot_to_roster_id": {str(slot): slot for slot in range(1, 5)},
            "metadata": {
                "scoring_type": "half_ppr", "name": LEAGUE_NAME, **self.nomination,
                **{f"slot_name_{slot}": name for slot, name in enumerate(TEAM_NAMES, 1)}},
        }


@pytest.fixture
def start(real_app, players, projections, monkeypatch):
    """Track an invented mock draft and install the recorder in the real app."""

    def start(draft_type, **settings):
        draft = MockDraft(draft_type, settings, players, projections)

        class FakeSleeperClient:
            get_json = staticmethod(draft.answer)

            def close(self):
                pass

        monkeypatch.setattr("ffdo.ingest.client.SleeperClient", FakeSleeperClient)
        monkeypatch.setattr(sources, "fetch_json", draft.answer)

        # The app tells preseason projections by their own dates, not by the clock.
        # Only the recorder's day matters: one clock in the server, one in the command.
        clock = SimpleNamespace(now=T0)
        monkeypatch.setattr(web, "_now", lambda: clock.now)
        monkeypatch.setattr(cli, "_now", lambda: clock.now)
        # The scheduled recordings of that day are not what is replayed here.
        monkeypatch.setattr(web, "check", lambda *args: [])

        for provider in ("sleeper", "espn"):
            app_mod._STORE.put_credential(ProviderCredential(
                provider=provider, user_identifier=USERNAME, espn_s2=ESPN_S2, swid=SWID,
                updated_at=T0.isoformat()))
        app_mod._STORE.upsert(_league(
            KEY, name=LEAGUE_NAME, user_id=USER_IDS[0], roster_id=None, draft_id=DRAFT_ID,
            draft_type=draft_type, draft_status="drafting", num_teams=4, is_mock=True,
            raw_settings=draft._draft()))

        # The recorder's child process, without the process.
        commands = []

        def spawn(args):
            commands.append((args, cli.main(args)))
            return commands[-1][1] == 0

        recorder = web.install(real_app, lambda: app_mod._STORE, check_every=3600.0, spawn=spawn)
        return SimpleNamespace(draft=draft, clock=clock, recorder=recorder, commands=commands,
                               client=TestClient(real_app))

    return start


def _open(replay, page):
    """Open a page of the draft room and let the recorder finish with it."""
    response = replay.client.get(f"/api/leagues/{quote(KEY, safe='')}/{page}")
    assert response.status_code == 200
    replay.recorder.drain()
    _wait_until(lambda: not _recorder_threads("recorder-snapshot"))
    replay.clock.now += timedelta(minutes=1)
    return response.json()


def _unpack(archive_path, folder):
    """The recordings in an export, after checking that it names nobody."""
    with zipfile.ZipFile(archive_path) as archive:
        assert "recordings.sqlite" in archive.namelist()
        archive.extractall(folder)
    recordings = folder / "recordings.sqlite"
    # The raw bytes too, since a database file can keep what was deleted from it.
    text = _stored_text(recordings) + "".join(
        file.read_bytes().decode("latin-1") for file in folder.rglob("*") if file.is_file())
    assert KEY in text
    assert [name for name in IDENTITIES if name in text] == []
    return RecordingStore(recordings)


def _check_projections(store):
    """That day's projections and ADP are there, from both sources, for this draft."""
    saved = {row.source: row for row in store.load("season_projections", slot=DRAFT_DAY)}
    assert set(saved) == {"sleeper", "espn"}
    assert {(row.season, row.captured_at) for row in saved.values()} == {(2026, T0.isoformat())}

    sleeper = {player["id"]: player for player in saved["sleeper"].payload["players"]}
    assert sleeper["9221"]["name"] == "Jahmyr Gibbs"
    assert sleeper["9221"]["stats"]["adp_half_ppr"] == 1.8  # from the real draft day
    assert sleeper["9221"]["stats"]["pts_half_ppr"] > 200
    [espn] = saved["espn"].payload["players"]
    assert (espn["id"], espn["points"]) == (9001, 301.5)
    assert espn["ownership"]["averageDraftPosition"] == 3.4


def _check_boards(store, shown, keys):
    """The advice shown at each number of picks made is there, for the players still left."""
    assert [set(board) for board in shown] == [keys | _NOT_SAVED] * len(shown)
    saved = store.load("draft_board", league_key=KEY)
    assert [row.slot for row in saved] == [
        f"{DRAFT_ID}:2026-08-24:{n}" for n in range(len(shown))]
    for made, (row, board) in enumerate(zip(saved, shown, strict=True)):
        assert set(row.payload) == keys | {"your_roster_id"}
        assert row.payload["players"]
        assert max(player["vor"] for player in row.payload["players"]) > 0
        assert row.captured_at.startswith("2026-08-25T01:")
        drafted = {player["player_id"] for player in board["players"] if player["drafted"]}
        assert len(drafted) == made
        yours = [roster["roster_id"] for roster in board["rosters"] if roster["is_you"]]
        assert row.payload == {key: board[key] for key in keys} | {
            "your_roster_id": yours[0] if yours else None,
            "players": [p for p in board["players"] if p["player_id"] not in drafted]}


def _check_picks(store, expected):
    """`expected` holds (round, slot, player, amount) for each pick, in order."""
    [row] = store.load("draft_picks", league_key=KEY)
    assert (row.slot, row.source, row.season) == (DRAFT_ID, "sleeper", 2026)
    assert row.payload["picks"] == [
        {"pick_no": number, "round": rnd, "draft_slot": slot, "roster_id": None,
         "player_id": player_id, "is_keeper": None, "amount": amount}
        for number, (rnd, slot, player_id, amount) in enumerate(expected, 1)]
    assert row.payload["draft"]["slot_to_roster_id"] == {"1": 1, "2": 2, "3": 3, "4": 4}
    assert row.payload["draft"]["scoring_type"] == "half_ppr"


def _check_settings(store, draft_type):
    """What was drafted for is there, without the names stored next to it."""
    [row] = store.load("league_settings", league_key=KEY)
    assert (row.payload["draft_type"], row.payload["num_teams"], row.payload["is_mock"]) == (
        draft_type, 4, True)
    assert row.payload["scoring_settings"] == {"rec": 0.5}


def _check_nothing_failed(replay, store, caplog):
    assert replay.recorder.failures == {}
    assert [r.getMessage() for r in caplog.records if r.name.startswith("ffdo.recorder")] == []
    assert store.problems() == []
    # The snapshot was asked for once, however many boards were opened.
    assert replay.commands == [(["draft", KEY], 0)]


def test_mock_draft_day_can_be_read_back(start, by_adp, tmp_path, caplog):
    replay = start("snake", rounds=4, slots_rb=1, slots_wr=1, slots_te=1, slots_flex=1)
    draft = replay.draft
    # You have the first pick and the last, so there is something to plan until the end.
    order = [1, 2, 3, 4, 4, 3, 2, 1] * 2
    yours = [1, 8, 9, 16]

    shown = []
    with replay.client:
        _wait_until(lambda: replay.recorder.store.load("league_settings"))
        for player_id, slot in zip(by_adp, order):
            shown.append(_open(replay, "board"))
            assert _open(replay, "board/live")["picks_made"] == len(draft.picks)
            draft.pick(player_id, slot)
        draft.status = "complete"
        assert _open(replay, "board") == {"draft_status": "complete", "is_mock": True}
        download = replay.client.get("/api/recordings/export")

    archive = tmp_path / "download.zip"
    archive.write_bytes(download.content)
    store = _unpack(archive, tmp_path / "elsewhere")

    _check_projections(store)
    _check_boards(store, shown, SNAKE_BOARD)
    advice = [row.payload for row in store.load("draft_board")]
    assert all(board["cost_of_waiting"] for board in advice)
    # The app plans a Sleeper draft from your first pick on, as that shows it your seat.
    assert [[pick["pick_no"] for pick in board["snake_plan"]["picks"]] for board in advice[1:]
            ] == [[number for number in yours if number > made] for made in range(1, 16)]
    _check_picks(store, [(n // 4 + 1, slot, by_adp[n], None)
                         for n, slot in enumerate(order)])
    # The way the README says to find your own picks.
    assert [board["your_roster_id"] for board in advice] == [None] + [1] * 15
    [result] = [row.payload for row in store.load("draft_picks")]
    assert [pick["pick_no"] for pick in result["picks"] if result["draft"]["slot_to_roster_id"][
        str(pick["draft_slot"])] == advice[-1]["your_roster_id"]] == yours
    assert store.bids() == []
    _check_settings(store, "snake")
    _check_nothing_failed(replay, store, caplog)


def test_mock_auction_bids_can_be_read_back(start, by_adp, tmp_path, monkeypatch, caplog):
    # The hook has no setting for this, and a second between polls is long for a test.
    monkeypatch.setattr(web, "BidWatcher", partial(BidWatcher, interval=0.001))
    replay = start("auction", rounds=1, budget=200, slots_flex=1)
    draft = replay.draft
    # For each player, who nominates and then (amount, bidder, slots that have passed).
    lots = [
        (1, [(1, 1, ""), (40, 3, ""), (41, 2, "4"), (41, 2, "4,1")]),
        (2, [(5, 2, "")]),
        (3, [(1, 3, ""), (62, 4, "1")]),
        (4, [(2, 4, ""), (3, 1, "")]),
    ]

    def bid(**metadata):
        """Change the draft, and wait until the watcher has fetched it."""
        draft.nomination = metadata
        # Two polls, because the first may have begun before the change.
        seen = draft.watched + 2
        _wait_until(lambda: draft.watched >= seen)

    shown, bids, picks = [], [], []
    with replay.client:
        _wait_until(lambda: replay.recorder.store.load("league_settings"))
        for player_id, (nominating, offers) in zip(by_adp, lots):
            shown.append(_open(replay, "board"))
            for amount, bidder, passed in offers:
                bid(nominated_player_id=player_id, highest_offer=str(amount),
                    offering_slot=str(bidder), nominating_slot=str(nominating),
                    passed_slots=passed, offering_user_id=USER_IDS[bidder - 1],
                    nominating_user_id=USER_IDS[nominating - 1])
                assert _open(replay, "board/live")["live_nomination"] == {
                    "player_id": player_id, "bid": amount}
                bids.append({
                    "draft_id": DRAFT_ID, "player_id": player_id, "amount": amount,
                    "offering_slot": bidder, "nominating_slot": nominating,
                    "passed_slots": [int(slot) for slot in passed.split(",") if slot]})
            draft.pick(player_id, bidder, amount)
            picks.append((1, bidder, player_id, amount))
            bid()  # sold, and nobody is nominated yet
        draft.status = "complete"
        _wait_until(lambda: not _recorder_threads("recorder-bids"))
        assert _open(replay, "board") == {"draft_status": "complete", "is_mock": True}

    archive = tmp_path / "export.zip"
    assert cli.main(["export", str(archive)]) == 0
    store = _unpack(archive, tmp_path / "elsewhere")

    assert [{key: value for key, value in row.items() if key != "seen_at"}
            for row in store.bids(DRAFT_ID)] == bids
    _check_projections(store)
    _check_boards(store, shown, AUCTION_BOARD)
    assert all(row.payload["optimal_plan"]["slots"] for row in store.load("draft_board"))
    _check_picks(store, picks)
    _check_settings(store, "auction")
    [auction] = auctions(store)
    assert (auction.league_key, auction.bids) == (KEY, len(bids))
    _check_nothing_failed(replay, store, caplog)
