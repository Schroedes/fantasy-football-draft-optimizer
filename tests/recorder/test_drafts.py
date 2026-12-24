from __future__ import annotations

import logging
import sqlite3
import threading
import zlib
from contextlib import closing
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from ffdo.api import board as board_mod
from ffdo.domain.models import (
    DraftPick,
    DraftState,
    LeagueProfile,
    PlayerProfile,
    ProviderCredential,
    TeamProfile,
    TrackedLeague,
    ValuedPlayer,
)
from ffdo.ingest.espn.client import EspnClient
from ffdo.recorder import drafts, sources
from ffdo.recorder.drafts import (
    Auction,
    BidWatcher,
    auctions,
    finish_draft,
    finish_drafts,
    is_complete,
    save_board,
)
from ffdo.recorder.store import RecordingStore

T0 = datetime(2026, 8, 25, 1, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

SLEEPER, MOCK, ESPN = "sleeper:L1:2026", "sleeper-mock:D1:2026", "espn:77:2026"
SECRET_S2, SECRET_SWID = "s2-very-secret", "{11111111-2222-3333-4444-555555555555}"
CREDENTIAL = ProviderCredential(
    provider="espn", user_identifier=SECRET_SWID, espn_s2=SECRET_S2, swid=SECRET_SWID,
    updated_at="2026-08-01T00:00:00+00:00")


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "recordings.sqlite"


@pytest.fixture
def store(path):
    return RecordingStore(path)


def _league(key=SLEEPER, draft_id="D1"):
    provider, league_id, season = key.split(":")
    return TrackedLeague(
        league_key=key, provider=provider, provider_league_id=league_id,
        season=int(season), name="Test League", user_id="U1", roster_id=3,
        draft_id=draft_id, draft_type="auction", draft_status="drafting",
        num_teams=12, budget=200, rounds=13, roster_positions=("QB", "RB", "BN"),
        scoring_settings={"rec": 0.5}, fmt="redraft", format_override=None,
        raw_settings={}, is_mock=provider == "sleeper-mock",
        tracked_at="2026-08-02T00:00:00+00:00",
        last_refreshed_at="2026-08-02T00:00:00+00:00",
    )


def _board(picks_made=0, **overrides):
    body = {
        "format": "auction", "draft_status": "drafting", "is_mock": False,
        "live_nomination": {"player_id": "p1", "bid": 4}, "inflation": 1.1,
        "optimal_plan": {"slots": []}, "picks_made": picks_made,
        "players": [{"player_id": "p1", "drafted": False}, {"player_id": "p2", "drafted": True}],
        "rosters": [{"roster_id": 1, "team_name": "Invented Team", "players": []}],
        "history": [{"pick_no": 1, "team_name": "Invented Team"}],
    }
    return {**body, **overrides}


def _no_credential():
    raise AssertionError("the ESPN login is not needed here")


def _stored_text(path):
    """Everything in the file, payloads decompressed."""
    with closing(sqlite3.connect(path)) as conn:
        text = "\n".join(conn.iterdump())
        for (data,) in conn.execute("SELECT data FROM payloads"):
            text += zlib.decompress(data).decode()
    return text


# -- boards -----------------------------------------------------------------

def test_the_first_board_at_each_number_of_picks_is_kept(store):
    league = _league()

    saved = [save_board(store, league, _board(picks, inflation=inflation), T0 + n * MINUTE)
             for n, (picks, inflation) in enumerate([(0, 1.0), (0, 1.1), (1, 1.2)])]

    assert saved == [True, False, True]
    rows = store.load("draft_board")
    assert [(r.slot, r.source, r.league_key, r.season, r.captured_at) for r in rows] == [
        ("D1:2026-08-24:0", "app", SLEEPER, 2026, T0.isoformat()),
        ("D1:2026-08-24:1", "app", SLEEPER, 2026, (T0 + 2 * MINUTE).isoformat()),
    ]
    assert [r.payload["inflation"] for r in rows] == [1.0, 1.2]


def test_an_early_look_does_not_block_the_board_of_draft_day(store, espn):
    # ESPN's count stays at 0 for the whole draft.
    league = _league(ESPN, "77")
    early = T0 - 2 * DAY
    saved = [save_board(store, league, _board(0, inflation=inflation), at)
             for inflation, at in ((1.0, early), (1.1, early + HOUR), (1.2, T0), (1.3, T0 + HOUR))]

    assert saved == [True, False, True, False]
    rows = store.load("draft_board")
    assert [(r.slot, r.payload["inflation"]) for r in rows] == [
        ("77:2026-08-22:0", 1.0), ("77:2026-08-24:0", 1.2)]

    espn({"draftDetail": {"drafted": True, "picks": [_espn_pick(1, 4001)]}})
    _finish_all(store, T0 + 2 * HOUR, lambda: CREDENTIAL)
    assert [r.slot for r in store.load("draft_picks")] == ["77"]


@pytest.mark.parametrize("rosters, expected", [
    ([{"roster_id": 4, "is_you": False}, {"roster_id": 7, "is_you": True}], 7),
    ([{"roster_id": 4, "is_you": False}], None),
    ([], None),
])
def test_a_board_tells_which_seat_is_yours(store, rosters, expected):
    save_board(store, _league(), _board(rosters=rosters), T0)

    [row] = store.load("draft_board")
    assert row.payload["your_roster_id"] == expected


def test_a_saved_board_has_undrafted_players_and_no_teams(store, path):
    body = _board()

    save_board(store, _league(), body, T0)

    [row] = store.load("draft_board")
    assert row.payload["players"] == [{"player_id": "p1", "drafted": False}]
    assert row.payload["optimal_plan"] == {"slots": []}
    assert not {"rosters", "history"} & set(row.payload)
    assert "Invented Team" not in _stored_text(path)
    assert body == _board()  # the caller's copy is untouched


@pytest.mark.parametrize("body", [
    _board(draft_status="complete"),
    {"draft_status": "complete", "is_mock": False},
    {"detail": "something else"},
])
def test_a_complete_or_minimal_body_is_not_a_board(store, body):
    assert save_board(store, _league(), body, T0) is False
    assert store.index() == []


def _built_board(fmt):
    """A board from the app's own builder, as `get_board` returns it."""
    league = LeagueProfile(league_id="L1", season=2026, num_teams=2,
                           roster_positions=("RB", "RB"), scoring_settings={}, budget=200)
    valued = {f"p{n}": ValuedPlayer(
        profile=PlayerProfile(player_id=f"p{n}", first_name="Test", last_name=f"Player{n}",
                              position="RB", team="SF", age=25, years_exp=3,
                              injury_status=None, active=True),
        projected_points=100.0, adjusted_points=100.0, vor=50.0 - n, tier=1, adjustments={},
    ) for n in range(6)}
    state = DraftState(
        draft_id="D1", draft_type=fmt, status="drafting", num_teams=2, rounds=2, budget=200,
        picks=(DraftPick(pick_no=1, round=1, draft_slot=1, roster_id=1, picked_by="user-id-9",
                         player_id="p0", amount=20),),
        nominated_player_id="p1", current_bid=3)
    teams = {1: TeamProfile(1, "Invented Team"), 2: TeamProfile(2, "Made-up Squad")}
    if fmt == "auction":
        board = board_mod.build_auction_board(
            league, state, valued, dict.fromkeys(valued, 10.0), roster_id=1, teams=teams)
    else:
        board = board_mod.build_snake_board(
            league, state, valued, {}, {}, {"picks": []}, roster_id=1, teams=teams)
    return {**board, "is_mock": False}


@pytest.mark.parametrize("fmt, own_keys", [
    ("auction", {"live_nomination", "inflation", "budget", "optimal_plan"}),
    ("snake", {"cost_of_waiting", "snake_plan"}),
])
def test_the_apps_own_boards_are_saved_without_names(store, path, fmt, own_keys):
    body = _built_board(fmt)
    assert "Invented Team" in str(body)  # or this test would prove nothing

    assert save_board(store, _league(), body, T0) is True

    [row] = store.load("draft_board")
    # A new key fails this on purpose: check that it names nobody before adding it.
    assert set(row.payload) == own_keys | {
        "format", "draft_status", "picks_made", "players", "is_mock", "your_roster_id"}
    assert row.payload["your_roster_id"] == 1
    assert [player["player_id"] for player in row.payload["players"]] == [
        "p1", "p2", "p3", "p4", "p5"]
    text = _stored_text(path)
    for private in ("Invented Team", "Made-up Squad", "user-id-9"):
        assert private not in text


def test_a_board_already_saved_is_not_prepared_again(store, monkeypatch):
    save_board(store, _league(), _board(), T0)

    def refuse(*args, **kwargs):
        raise AssertionError("saving cleans and hashes the whole board")

    monkeypatch.setattr(store, "save", refuse)
    assert save_board(store, _league(), _board(), T0 + MINUTE) is False


def test_is_complete():
    assert is_complete({"draft_status": "complete", "is_mock": True})
    assert not is_complete(_board())
    assert not is_complete({})


# -- final picks ------------------------------------------------------------

def _draft(status="complete", **overrides):
    return {
        "draft_id": "D1", "type": "auction", "status": status, "season": "2026",
        "start_time": 1, "last_picked": 2, "settings": {"teams": 12, "budget": 200},
        "slot_to_roster_id": {"1": 1}, "draft_order": {"user-id-9": 1},
        "creators": ["user-id-9"], "metadata": {"scoring_type": "ppr", "name": "Private Name"},
        **overrides,
    }


def _pick(pick_no, **overrides):
    return {
        "pick_no": pick_no, "round": 1, "draft_slot": pick_no, "roster_id": pick_no,
        "player_id": f"p{pick_no}", "picked_by": "user-id-9", "is_keeper": None,
        "metadata": {"amount": "12", "first_name": "Test"}, **overrides,
    }


class Sleeper:
    """Stands in for the draft endpoints. Set an attribute to an exception to break one."""

    def __init__(self):
        self.calls = []
        self.meta = _draft()
        self.picks = [_pick(1), _pick(2, metadata=None, is_keeper=True)]

    def answer(self, name, draft_id):
        self.calls.append((name, draft_id))
        value = getattr(self, name)
        if isinstance(value, Exception):
            raise value
        return value


@pytest.fixture
def sleeper(monkeypatch):
    fake = Sleeper()
    monkeypatch.setattr(sources, "draft", lambda draft_id: fake.answer("meta", draft_id))
    monkeypatch.setattr(sources, "draft_picks", lambda draft_id: fake.answer("picks", draft_id))
    return fake


def _finish(store, key=SLEEPER, now=T0, draft_id="D1", credential=_no_credential):
    return finish_draft(store, key, draft_id, 2026, now, espn_credential=credential)


def test_sleeper_picks_are_saved_once_complete(store, path, sleeper):
    assert _finish(store) is True

    [row] = store.load("draft_picks")
    assert (row.slot, row.source, row.league_key, row.season) == ("D1", "sleeper", SLEEPER, 2026)
    assert row.payload == {
        "draft": {"type": "auction", "status": "complete", "season": "2026", "start_time": 1,
                  "last_picked": 2, "settings": {"teams": 12, "budget": 200},
                  "slot_to_roster_id": {"1": 1}, "scoring_type": "ppr"},
        "picks": [
            {"pick_no": 1, "round": 1, "draft_slot": 1, "roster_id": 1, "player_id": "p1",
             "amount": 12, "is_keeper": None},
            {"pick_no": 2, "round": 1, "draft_slot": 2, "roster_id": 2, "player_id": "p2",
             "amount": None, "is_keeper": True},
        ],
    }
    text = _stored_text(path)
    assert "user-id-9" not in text and "Private Name" not in text


def test_saved_picks_are_not_fetched_again(store, sleeper):
    _finish(store)
    sleeper.calls.clear()

    assert _finish(store) is False
    assert sleeper.calls == []


@pytest.mark.parametrize("status", ["pre_draft", "drafting", "paused", None])
def test_an_unfinished_draft_saves_nothing_and_is_not_a_problem(store, sleeper, status):
    sleeper.meta = httpx.ReadTimeout("slow")
    _finish(store)
    assert store.problems()

    sleeper.meta = _draft(status)

    assert _finish(store) is False
    assert store.index() == [] and store.problems() == []


def test_a_complete_draft_without_picks_is_a_failure(store, sleeper):
    sleeper.picks = []

    assert _finish(store) is False
    assert store.index() == []
    assert [p.status for p in store.problems()] == ["failed"]


def test_a_store_that_cannot_be_written_does_not_raise(store, sleeper, monkeypatch):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "save", locked)
    monkeypatch.setattr(store, "note", locked)

    assert _finish(store) is False


@pytest.mark.parametrize("status", ["complete", "drafting"])
def test_a_store_that_fails_in_another_way_does_not_raise_either(
        store, sleeper, monkeypatch, caplog, status):
    def refused(*args, **kwargs):
        raise PermissionError("C:/Users/private-name/recordings.sqlite")

    sleeper.meta = _draft(status)
    for method in ("save", "note", "clear_problem"):
        monkeypatch.setattr(store, method, refused)

    assert _finish(store) is False
    assert "PermissionError" in caplog.text and "private-name" not in caplog.text


# -- ESPN -------------------------------------------------------------------

@pytest.fixture
def espn(monkeypatch):
    """The app's own client over canned responses. Returns the requests it made."""
    requests = []

    def install(body, status=200):
        def answer(request):
            requests.append(request)
            return httpx.Response(status, json=body)

        monkeypatch.setattr(drafts, "EspnClient", lambda s2, swid: EspnClient(
            s2, swid, transport=httpx.MockTransport(answer)))
        return requests

    return install


def _espn_pick(number, player_id, **overrides):
    return {"overallPickNumber": number, "roundId": 1, "roundPickNumber": number,
            "teamId": number, "playerId": player_id, "bidAmount": 0, "keeper": False,
            "memberId": SECRET_SWID, **overrides}


def test_espn_picks_skip_placeholders_and_keep_no_login(store, path, espn):
    requests = espn({"id": 77, "members": [{"id": SECRET_SWID}], "draftDetail": {
        "drafted": True,
        "picks": [_espn_pick(1, 4001), _espn_pick(2, -1),
                  _espn_pick(3, -16034, bidAmount=7, keeper=True)],
    }})

    assert _finish(store, ESPN, draft_id="77", credential=lambda: CREDENTIAL) is True

    [request] = requests
    assert str(request.url).endswith(
        "/seasons/2026/segments/0/leagues/77?view=mSettings&view=mDraftDetail")
    assert SECRET_S2 in request.headers["cookie"]
    [row] = store.load("draft_picks")
    assert (row.slot, row.source, row.league_key) == ("77", "espn", ESPN)
    assert row.payload == {"picks": [
        {"pick_no": 1, "round": 1, "roster_id": 1, "espn_player_id": 4001, "amount": 0,
         "is_keeper": False},
        {"pick_no": 3, "round": 1, "roster_id": 3, "espn_player_id": -16034, "amount": 7,
         "is_keeper": True},
    ]}
    text = _stored_text(path)
    assert SECRET_S2 not in text and SECRET_SWID.strip("{}") not in text


def test_an_unfinished_espn_draft_is_not_a_problem(store, espn):
    espn({"draftDetail": {"drafted": False, "inProgress": True, "picks": [_espn_pick(1, -1)]}})

    assert _finish(store, ESPN, draft_id="77", credential=lambda: CREDENTIAL) is False
    assert store.index() == [] and store.problems() == []


@pytest.mark.parametrize("credential", [
    None,
    ProviderCredential("espn", "x", espn_s2=None, swid=None, updated_at=""),
])
def test_a_missing_espn_login_is_noted(store, credential):
    assert _finish(store, ESPN, draft_id="77", credential=lambda: credential) is False

    [problem] = store.problems()
    assert (problem.kind, problem.slot, problem.source, problem.league_key, problem.status) == (
        "draft_picks", "77", "espn", ESPN, "failed")


def test_a_failing_espn_request_leaks_nothing(store, path, espn, caplog):
    caplog.set_level(logging.DEBUG)
    espn({"message": SECRET_SWID}, status=401)

    assert _finish(store, ESPN, draft_id="77", credential=lambda: CREDENTIAL) is False

    [problem] = store.problems()
    assert problem.detail == "HTTPStatusError 401"
    for text in (_stored_text(path), caplog.text):
        assert SECRET_S2 not in text and SECRET_SWID.strip("{}") not in text


# -- finishing what was started ---------------------------------------------

def _finish_all(store, now, credential=_no_credential):
    finish_drafts(store, now, espn_credential=credential)


def test_a_mock_that_is_no_longer_tracked_is_still_finished(store, sleeper):
    save_board(store, _league(MOCK), _board(0), T0)
    save_board(store, _league(MOCK), _board(5), T0 + MINUTE)

    _finish_all(store, T0 + 10 * MINUTE)

    [row] = store.load("draft_picks")
    assert (row.slot, row.source, row.league_key, row.season) == ("D1", "sleeper", MOCK, 2026)
    assert sleeper.calls == [("meta", "D1"), ("picks", "D1")]

    _finish_all(store, T0 + 60 * MINUTE)
    assert len(sleeper.calls) == 2


def test_espn_drafts_are_finished_from_their_key(store, espn):
    espn({"draftDetail": {"drafted": True, "picks": [_espn_pick(1, 4001)]}})
    save_board(store, _league(ESPN, "77"), _board(), T0)

    _finish_all(store, T0 + MINUTE, lambda: CREDENTIAL)

    assert store.has("draft_picks", "77", "espn", ESPN)


def test_a_failure_is_retried_after_half_an_hour(store, sleeper):
    save_board(store, _league(), _board(), T0)
    sleeper.meta = httpx.ReadTimeout("slow")
    _finish_all(store, T0)
    assert [p.status for p in store.problems()] == ["failed"]

    _finish_all(store, T0 + 29 * MINUTE)
    assert len(sleeper.calls) == 1

    sleeper.meta = _draft()
    _finish_all(store, T0 + 30 * MINUTE)
    assert store.has("draft_picks", "D1", "sleeper", SLEEPER)
    assert store.problems() == []


def test_one_failing_draft_does_not_stop_the_others(store, sleeper):
    save_board(store, _league(ESPN, "77"), _board(), T0)
    save_board(store, _league(), _board(), T0)

    _finish_all(store, T0 + MINUTE, lambda: None)

    assert store.has("draft_picks", "D1", "sleeper", SLEEPER)
    assert [(p.league_key, p.status) for p in store.problems()] == [(ESPN, "failed")]


def test_a_board_opened_weeks_before_the_draft_still_gets_its_picks(store, sleeper):
    opened = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
    completed = datetime(2026, 8, 25, 3, 0, tzinfo=timezone.utc)
    save_board(store, _league(), _board(), opened)
    sleeper.meta = _draft("pre_draft")
    for hours in range(48, 0, -1):
        _finish_all(store, completed - hours * HOUR)
    assert store.load("draft_picks") == [] and store.problems() == []

    sleeper.meta = _draft()
    for hours in range(7):
        _finish_all(store, completed + hours * HOUR)

    [row] = store.load("draft_picks")
    assert datetime.fromisoformat(row.captured_at) <= completed + 6 * HOUR


def test_an_unfinished_draft_is_checked_often_only_on_its_first_day(store, sleeper):
    sleeper.meta = _draft("drafting")
    save_board(store, _league(), _board(0), T0 - 3 * DAY)
    save_board(store, _league(), _board(1), T0)  # the latest board is what counts

    for minutes in (0, 5, 10, 23 * 60 + 59):
        _finish_all(store, T0 + minutes * MINUTE)
    assert len(sleeper.calls) == 4

    checked = []
    for minutes in range(24 * 60, 48 * 60, 30):
        sleeper.calls.clear()
        _finish_all(store, T0 + minutes * MINUTE)
        if sleeper.calls:
            checked.append(minutes // 60)
    assert checked == [24, 30, 36, 42]
    assert store.problems() == []


def test_a_failure_waits_six_hours_once_the_board_is_a_day_old(store, sleeper):
    sleeper.meta = httpx.ReadTimeout("slow")
    save_board(store, _league(), _board(), T0)
    failed = T0 + DAY - MINUTE

    _finish_all(store, failed)
    _finish_all(store, failed + 6 * HOUR - MINUTE)
    assert len(sleeper.calls) == 1
    _finish_all(store, failed + 6 * HOUR)
    assert len(sleeper.calls) == 2


@pytest.mark.parametrize("method", ["cache_get", "cache_put"])
def test_failing_to_remember_a_check_does_not_stop_the_others(store, sleeper, monkeypatch, method):
    save_board(store, _league(draft_id="D1"), _board(), T0)
    save_board(store, _league("sleeper:L2:2026", draft_id="D2"), _board(), T0)
    sleeper.meta = _draft("drafting")
    real = getattr(store, method)
    tried = []

    def locked_once(*args, **kwargs):
        tried.append(args[0])
        if len(tried) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(store, method, locked_once)
    _finish_all(store, T0 + 2 * DAY)

    assert sorted(tried) == ["draft_check:D1", "draft_check:D2"]
    assert ("meta", tried[1].removeprefix("draft_check:")) in sleeper.calls


def test_gives_up_120_days_after_the_latest_board(store, sleeper):
    sleeper.meta = _draft("drafting")
    latest = T0 + 3 * DAY
    save_board(store, _league(), _board(0), T0)
    save_board(store, _league(), _board(1), latest)

    _finish_all(store, latest + 120 * DAY)
    assert len(sleeper.calls) == 1 and store.problems() == []

    _finish_all(store, latest + 120 * DAY + 6 * HOUR)
    _finish_all(store, latest + 121 * DAY)
    assert len(sleeper.calls) == 1
    [problem] = store.problems()
    assert (problem.slot, problem.source, problem.status, problem.updated_at) == (
        "D1", "sleeper", "missed", (latest + 120 * DAY + 6 * HOUR).isoformat())


def test_a_newer_board_revives_a_draft_that_was_given_up(store, sleeper):
    sleeper.meta = _draft("pre_draft")
    save_board(store, _league(), _board(0), T0)
    _finish_all(store, T0 + 121 * DAY)
    assert [p.status for p in store.problems()] == ["missed"]

    drafting = T0 + 127 * DAY
    sleeper.meta = _draft("drafting")
    save_board(store, _league(), _board(1), drafting)
    _finish_all(store, drafting)
    assert store.problems() == []
    save_board(store, _league(), _board(50), drafting + HOUR)
    sleeper.meta = _draft()
    _finish_all(store, drafting + 2 * HOUR)

    assert store.has("draft_picks", "D1", "sleeper", SLEEPER)
    assert store.problems() == []


def test_times_noted_by_a_clock_that_ran_ahead_do_not_delay_a_draft(store, sleeper):
    save_board(store, _league(), _board(), T0 - 100 * DAY)
    sleeper.meta = httpx.ReadTimeout("slow")
    _finish_all(store, T0 + 10 * DAY)  # the clock is ahead: a failure, then a look, then giving up
    sleeper.meta = _draft("drafting")
    _finish_all(store, T0 + 11 * DAY)
    sleeper.calls.clear()

    _finish_all(store, T0)
    assert sleeper.calls == [("meta", "D1")]

    _finish_all(store, T0 + 30 * DAY)
    assert [p.status for p in store.problems()] == ["missed"]
    sleeper.meta = _draft()
    _finish_all(store, T0 + 6 * HOUR)
    assert store.has("draft_picks", "D1", "sleeper", SLEEPER)
    assert store.problems() == []


@pytest.mark.parametrize("method", ["index", "problems"])
def test_a_locked_file_does_not_stop_the_caller(store, sleeper, monkeypatch, caplog, method):
    save_board(store, _league(), _board(), T0)

    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, method, locked)
    _finish_all(store, T0)

    assert sleeper.calls == []
    assert "OperationalError" in caplog.text


# -- bids -------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _bid(amount, slot="1", player="p1", status="drafting", **metadata):
    return _draft(status, metadata={
        "nominated_player_id": player, "highest_offer": amount, "offering_slot": slot,
        "nominating_slot": "4", "passed_slots": "2,3", "offering_user_id": "user-id-9",
        **metadata})


@pytest.fixture
def feed(monkeypatch):
    """Answers each poll with the next item, raising it if it is an exception."""
    def install(*items):
        queue = list(items)

        def fake(draft_id):
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(sources, "draft", fake)

    return install


def _amounts(store):
    return [(row["player_id"], row["amount"], row["offering_slot"]) for row in store.bids("D1")]


def test_a_row_is_stored_for_each_new_bid(store, path, feed):
    feed(_bid("1", "4"), _bid("1", "4"), _bid("5", "2"), _bid("7", "3"))
    watcher = BidWatcher(store, "D1")

    assert [watcher.poll_once() for _ in range(4)] == [True] * 4

    assert _amounts(store) == [("p1", 1, 4), ("p1", 5, 2), ("p1", 7, 3)]
    first = store.bids("D1")[0]
    assert (first["nominating_slot"], first["passed_slots"]) == (4, [2, 3])
    assert datetime.fromisoformat(first["seen_at"]).utcoffset() == timedelta(0)
    assert "user-id-9" not in _stored_text(path)


def test_a_new_nomination_at_the_same_price_is_stored(store, feed):
    feed(_bid("1"), _bid(None, None, player=None), _bid("1", player="p2"))
    watcher = BidWatcher(store, "D1")

    for _ in range(3):
        watcher.poll_once()

    assert _amounts(store) == [("p1", 1, 1), ("p2", 1, 1)]


def test_a_poll_without_a_nomination_does_not_repeat_the_bid(store, feed):
    feed(_bid("1"), _draft("drafting", metadata={}), _bid("1"), _bid("2"))
    watcher = BidWatcher(store, "D1")

    for _ in range(4):
        watcher.poll_once()

    assert _amounts(store) == [("p1", 1, 1), ("p1", 2, 1)]


def test_a_new_watcher_does_not_store_the_last_bid_again(store, feed):
    feed(_bid("1"), _bid("1"), _bid("2"))
    BidWatcher(store, "D1").poll_once()

    restarted = BidWatcher(store, "D1")
    restarted.poll_once()
    restarted.poll_once()

    assert _amounts(store) == [("p1", 1, 1), ("p1", 2, 1)]


@pytest.mark.parametrize("raw, expected", [
    (None, []), ("", []), ([], []), ("5", [5]), ("5, 6", [5, 6]), (["5", 6], [5, 6]),
    (7, [7]), ("5,x", [5]), ([None, 6], [6]),
])
def test_passed_slots_in_any_form(store, feed, raw, expected):
    feed(_bid("1", passed_slots=raw))
    BidWatcher(store, "D1").poll_once()
    assert store.bids("D1")[0]["passed_slots"] == expected


def test_odd_and_missing_values_do_not_lose_the_bid(store, feed):
    feed(_draft("drafting", metadata={"nominated_player_id": 55, "highest_offer": "lots"}),
         _draft("drafting", metadata=None), _bid("3"))
    watcher = BidWatcher(store, "D1")

    assert [watcher.poll_once() for _ in range(3)] == [True] * 3
    assert _amounts(store) == [("55", None, None), ("p1", 3, 1)]


def test_a_failed_fetch_does_not_end_the_watch(store, feed):
    feed(_bid("1"), httpx.ReadTimeout("slow"), _bid("2"))
    watcher = BidWatcher(store, "D1")

    assert [watcher.poll_once() for _ in range(3)] == [True] * 3
    assert [amount for _, amount, _ in _amounts(store)] == [1, 2]


def test_a_bid_that_could_not_be_stored_is_tried_again(store, feed, monkeypatch):
    feed(_bid("1"), _bid("1"))
    add_bid = store.add_bid

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    watcher = BidWatcher(store, "D1")
    monkeypatch.setattr(store, "add_bid", locked)
    assert watcher.poll_once() is True
    monkeypatch.setattr(store, "add_bid", add_bid)
    assert watcher.poll_once() is True

    assert _amounts(store) == [("p1", 1, 1)]


def test_the_watch_ends_when_the_draft_is_complete(store, feed):
    feed(_bid("1"), _bid("2", status="complete"))
    watcher = BidWatcher(store, "D1")

    assert [watcher.poll_once(), watcher.poll_once()] == [True, False]
    assert len(store.bids("D1")) == 2


def test_the_watch_ends_after_two_quiet_minutes(store, feed):
    clock = Clock()
    feed(*[_bid(str(n)) for n in range(1, 4)])  # new bids do not keep it going
    watcher = BidWatcher(store, "D1", clock=clock)

    clock.now += 119
    assert watcher.poll_once() is True
    watcher.touch()
    clock.now += 119
    assert watcher.poll_once() is True
    clock.now += 1
    assert watcher.poll_once() is False
    assert len(store.bids("D1")) == 2


class Stop(threading.Event):
    """Records each wait instead of waiting, and is set after `waits` of them."""

    def __init__(self, waits):
        super().__init__()
        self.left = waits
        self.waited = []

    def wait(self, timeout=None):
        assert not self.is_set(), "still running after it was stopped"
        self.waited.append(timeout)
        self.left -= 1
        if self.left <= 0:
            self.set()
        return self.is_set()


def test_run_polls_until_stopped(store, feed):
    feed(_bid("1"), httpx.ReadTimeout("slow"), _bid("2"))
    stop = Stop(waits=3)

    BidWatcher(store, "D1", interval=0.5).run(stop)

    assert stop.waited == [0.5] * 3
    assert len(store.bids("D1")) == 2


def test_a_draft_that_is_not_on_is_polled_every_ten_seconds(store, feed):
    feed(httpx.ReadTimeout("slow"), _draft("pre_draft"), _bid("1"), httpx.ReadTimeout("slow"),
         _bid("1", status="paused"), _bid("2"))
    stop = Stop(waits=6)

    BidWatcher(store, "D1").run(stop)

    assert stop.waited == [10, 10, 1, 1, 10, 1]


def test_the_outcome_of_each_poll_is_reported(store, feed, monkeypatch):
    slow = httpx.ReadTimeout("slow")
    feed(slow, _bid("1"), _bid("2"), _draft("drafting", metadata={}), _bid("3"), _bid("3"))
    outcomes = []
    watcher = BidWatcher(store, "D1", on_poll=outcomes.append)
    watcher.poll_once()
    watcher.poll_once()
    assert outcomes == [slow, None]

    full = sqlite3.OperationalError("database or disk is full")

    def fail(*args, **kwargs):
        raise full

    with monkeypatch.context() as patched:
        patched.setattr(store, "add_bid", fail)
        watcher.poll_once()
        watcher.poll_once()  # the player was sold, so that bid is lost
    assert outcomes == [slow, None, full]
    watcher.poll_once()
    watcher.poll_once()
    assert outcomes == [slow, None, full, None, None]


def test_auctions_tell_how_many_bids_were_saved(store):
    def board(key, draft_id, day, **body):
        save_board(store, _league(key, draft_id), _board(**body), T0 + day * DAY)

    board(MOCK, "D1", 0)
    for n in range(3):
        store.add_bid("D1", player_id="p1", amount=n, offering_slot=1, nominating_slot=1,
                      passed_slots=[], seen_at=T0 + n * MINUTE)
    board("sleeper:L2:2026", "D2", 0)  # on, then paused
    board("sleeper:L2:2026", "D2", 1, draft_status="paused")
    board("sleeper:L3:2026", "D3", 0, draft_status="pre_draft")
    board("sleeper:L4:2026", "D4", 0)  # switched before it began
    board("sleeper:L4:2026", "D4", 1, format="snake")
    board(ESPN, "77", 0)  # ESPN doesn't publish bids
    store.add_bid("D9", player_id="p1", amount=1, offering_slot=1, nominating_slot=1,
                  passed_slots=[], seen_at=T0)  # its board could not be saved

    assert sorted(auctions(store), key=lambda auction: auction.draft_id) == [
        Auction("D1", MOCK, 3, (T0 + 2 * MINUTE).isoformat()),
        Auction("D2", "sleeper:L2:2026", 0, None),
        Auction("D9", "", 1, T0.isoformat())]


def test_run_returns_when_the_draft_completes_or_was_already_stopped(store, feed):
    feed(_bid("1", status="complete"))
    stop = Stop(waits=9)
    BidWatcher(store, "D1").run(stop)
    assert stop.waited == []

    stop.set()
    BidWatcher(store, "D1").run(stop)  # a poll would fail on the empty feed, then wait
    assert stop.waited == []
    assert len(store.bids("D1")) == 1


def test_a_lasting_failure_is_logged_about_once_a_minute(store, monkeypatch, caplog):
    clock = Clock()

    def down(draft_id):
        raise httpx.ReadTimeout("https://example.test/user-id-9")

    monkeypatch.setattr(sources, "draft", down)
    watcher = BidWatcher(store, "D1", clock=clock)
    for _ in range(121):
        watcher.touch()
        watcher.poll_once()
        clock.now += 1

    records = [r for r in caplog.records if r.name == "ffdo.recorder.drafts"]
    assert len(records) == 3
    assert "ReadTimeout" in records[0].getMessage()
    assert "user-id-9" not in caplog.text
