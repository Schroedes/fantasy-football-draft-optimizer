from __future__ import annotations

import asyncio
import errno
import io
import logging
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, StreamingResponse
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.store import LeagueStore
from ffdo.domain.models import ProviderCredential
from ffdo.recorder import install, page, sources, web
from ffdo.recorder.advice import fetch_pages
from ffdo.recorder.drafts import save_board
from ffdo.recorder.runner import Job, snapshot_for_draft
from ffdo.recorder.schedule import Slot
from ffdo.recorder.settings import save_league_settings
from ffdo.recorder.store import RecordingStore

from .test_runner import _league

T0 = datetime(2026, 8, 25, 1, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
SLEEPER, MOCK, ESPN = "sleeper:L1:2026", "sleeper-mock:D2:2026", "espn:77:2026"
SNAKE, DONE = "sleeper:L3:2026", "sleeper:L4:2026"
RECORDINGS = Path("data") / "recordings.sqlite"  # below the test's own folder
LEAGUES_DB = Path("data") / "ffdo.db"


def _wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.005)


def _recorder_threads(name="recorder-"):
    return [t for t in threading.enumerate() if t.name.startswith(name)]


@pytest.fixture(autouse=True)
def _no_threads_left():
    yield
    _wait_until(lambda: not _recorder_threads())


@pytest.fixture(autouse=True)
def _nothing_due(monkeypatch):
    """The loop of a served app does nothing here; tests of the loop patch this again."""
    monkeypatch.setattr(web, "check", lambda *args: [])
    monkeypatch.setattr(web, "finish_drafts", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "save_league_settings", lambda *args: None)


def _job(closes_in=timedelta(hours=8)):
    """A recording that is due at T0, until `closes_in` from then."""
    slot = Slot("evening", "evening:2026-08-25", T0, T0 + closes_in, 2026, 1)
    return Job("waivers", slot, "app", SLEEPER)


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = T0

    monkeypatch.setattr(web, "_now", lambda: Clock.now)
    return Clock


@pytest.fixture
def leagues():
    store = LeagueStore(LEAGUES_DB)
    for league in (
        _league(SLEEPER, draft_status="drafting"),
        _league(MOCK, draft_id="D2", draft_status="drafting", is_mock=True),
        _league(ESPN, draft_id="77", draft_status="drafting"),
        _league(SNAKE, draft_id="D3", draft_status="drafting", draft_type="snake"),
        _league(DONE, draft_id="D4", draft_status="complete"),
    ):
        store.upsert(league)
    return store


class Pages:
    """What the fake app answers. An exception is raised instead of returned."""

    def __init__(self):
        self.board = {
            "format": "auction", "draft_status": "drafting", "picks_made": 0,
            "players": [{"player_id": "p1", "drafted": False}], "rosters": [], "history": []}
        self.live = {"live_nomination": None, "picks_made": 0}
        self.lineup = {"swaps_suggested": 1,
                       "ledger": {"recorded_at": "2026-09-10T00:00:00+00:00", "followed": None}}
        self.waivers = {"remaining_budget": 40.0, "recommendations": []}


@pytest.fixture
def pages():
    return Pages()


def _fake_app(pages):
    app = FastAPI()

    def answer(body):
        if isinstance(body, Exception):
            raise body
        return body

    app.get("/api/leagues/{league_key}/board/live")(lambda league_key: answer(pages.live))
    app.get("/api/leagues/{league_key}/board")(lambda league_key: answer(pages.board))
    app.get("/api/leagues/{league_key}/lineup")(lambda league_key: answer(pages.lineup))
    app.get("/api/leagues/{league_key}/waivers")(lambda league_key: answer(pages.waivers))
    app.get("/api/leagues/{league_key}/season")(lambda league_key: {"season": 2026})
    return app


class Served:
    """A fake app with the recorder installed. `with` starts and stops its server."""

    def __init__(self, leagues, pages, **options):
        self.spawned = []
        self.app = _fake_app(pages)

        def spawn(args):
            self.spawned.append(args)
            return True

        self.recorder = install(self.app, lambda: leagues,
                                **{"spawn": spawn, "check_every": 3600.0, **options})
        self.client = TestClient(self.app)

    def __enter__(self):
        self.client.__enter__()
        return self

    def __exit__(self, *exc_info):
        self.client.__exit__(*exc_info)

    def get(self, league_key, page):
        """Open a page as the app's own front end does, and let the recorder finish."""
        response = self.client.get(f"/api/leagues/{quote(league_key, safe='')}/{page}")
        self.recorder.drain()
        _wait_until(lambda: not _recorder_threads("recorder-snapshot"))
        return response


@pytest.fixture
def served(leagues, pages):
    with Served(leagues, pages) as served:
        yield served


@pytest.fixture
def idle(leagues, pages):
    """The app installed but not served, so its recorder never starts by itself."""
    return Served(leagues, pages)


@pytest.fixture
def watchers(monkeypatch):
    """Bid watchers that only wait to be stopped, or for `end`."""

    class FakeWatcher:
        made = []

        def __init__(self, store, draft_id, *, on_poll):
            self.on_poll = on_poll
            self.draft_id, self.touches, self.end = draft_id, 0, threading.Event()
            self.made.append(self)

        def touch(self):
            self.touches += 1

        def run(self, stop):
            while not (stop.is_set() or self.end.is_set()):
                stop.wait(0.005)

    monkeypatch.setattr(web, "BidWatcher", FakeWatcher)
    return FakeWatcher.made


# -- the hook ---------------------------------------------------------------

def test_nothing_is_recorded_without_a_running_server(idle):
    for page in ("board", "board/live", "lineup", "waivers"):
        assert idle.client.get(f"/api/leagues/{SLEEPER}/{page}").status_code == 200

    assert not idle.recorder.running
    assert idle.spawned == [] and _recorder_threads() == []
    assert not RECORDINGS.exists()


def test_the_recorders_own_process_starts_no_second_recorder(idle, monkeypatch):
    monkeypatch.setattr(app_mod, "app", idle.app)

    pages = fetch_pages([(SLEEPER, "lineup"), (SLEEPER, "waivers")])

    assert pages[SLEEPER, "lineup"]["swaps_suggested"] == 1
    assert not idle.recorder.running
    assert idle.spawned == [] and _recorder_threads() == []
    assert not RECORDINGS.exists()


def test_importing_the_package_does_not_import_the_app():
    code = "import sys, ffdo.recorder; sys.exit('ffdo.api.app' in sys.modules)"
    source = Path(web.__file__).parents[2]

    assert subprocess.run([sys.executable, "-c", code], cwd=source).returncode == 0


def test_the_recorder_runs_exactly_as_long_as_the_server(leagues, pages):
    with Served(leagues, pages) as served:
        assert served.recorder.running
        assert len(_recorder_threads("recorder-loop")) == 1
    assert not served.recorder.running
    assert _recorder_threads() == []


@pytest.mark.parametrize("answer", [
    lambda: Response(b'{"swaps_suggested": 2}', headers={"X-One": "1", "ETag": '"a"'},
                     media_type="application/json"),
    lambda: StreamingResponse(iter([b'{"swaps', b'_suggested"', b": 2}"]),
                              media_type="application/json"),
    lambda: HTTPException(502, detail="upstream"),
])
def test_responses_are_unchanged(leagues, pages, answer):
    pages.lineup = answer()
    plain = TestClient(_fake_app(pages)).get(f"/api/leagues/{SLEEPER}/lineup")

    pages.lineup = answer()
    with Served(leagues, pages) as served:
        response = served.get(SLEEPER, "lineup")

    assert (response.status_code, response.headers.raw, response.content) == (
        plain.status_code, plain.headers.raw, plain.content)
    saved = RecordingStore(RECORDINGS).load("lineup_seen")
    assert [r.payload for r in saved] == (
        [{"swaps_suggested": 2}] if plain.status_code == 200 else [])


def _call(middleware, method="GET", path=f"/api/leagues/{SLEEPER}/lineup"):
    """Run one request; returns the `send` the middleware was given and what arrived there."""
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path}
    asyncio.run(middleware(scope, None, send))
    return send, sent


@pytest.mark.parametrize("method, path, is_copied", [
    ("GET", f"/api/leagues/{SLEEPER}/lineup", True),
    ("HEAD", f"/api/leagues/{SLEEPER}/lineup", False),
    ("POST", f"/api/leagues/{SLEEPER}/lineup", False),
    ("GET", f"/api/leagues/{SLEEPER}/season", False),
    ("GET", f"/api/leagues/{SLEEPER}/lineup/more", False),
    ("GET", "/healthz", False),
])
def test_only_the_four_pages_are_wrapped(idle, method, path, is_copied):
    given = []

    async def app(scope, receive, send):
        given.append(send)

    middleware = web._Middleware(app, idle.recorder)
    send, _ = _call(middleware, method, path)
    assert given.pop() is send  # nothing is wrapped until the recorder runs

    idle.recorder.running = True
    send, _ = _call(middleware, method, path)
    assert (given.pop() is not send) is is_copied


def test_each_message_is_passed_on_at_once_and_a_huge_body_is_not_kept(idle, monkeypatch):
    monkeypatch.setattr(web, "_MAX_BODY", 5)
    observed = []
    monkeypatch.setattr(idle.recorder, "observe", lambda *args: observed.append(args))
    idle.recorder.running = True

    def answer(*chunks):
        messages = [{"type": "http.response.start", "status": 200, "headers": []}] + [
            {"type": "http.response.body", "body": chunk, "more_body": n < len(chunks) - 1}
            for n, chunk in enumerate(chunks)]
        arrived = []

        async def app(scope, receive, send):
            for message in messages:
                await send(message)
                arrived.append(message)

        _, sent = _call(web._Middleware(app, idle.recorder))
        assert all(one is other for one, other in zip(sent, messages, strict=True))

    answer(b"12", b"345")
    answer(b"12", b"3456", b"7")

    assert observed == [(SLEEPER, "lineup", b"12345")]


# -- boards -----------------------------------------------------------------

def test_board_is_recorded_and_asks_for_a_draft_day_snapshot_once(
        leagues, pages, clock, monkeypatch, watchers):
    for name in ("sleeper_season", "espn_season"):
        monkeypatch.setattr(sources, name, lambda season: {"players": ["p1"]})
    is_working = False
    asked = []

    def spawn(args):
        asked.append(args)
        if is_working:
            snapshot_for_draft(RecordingStore(RECORDINGS), leagues.get(args[1]), clock.now)
        return True

    with Served(leagues, pages, spawn=spawn) as served:
        served.get(SLEEPER, "board")
        clock.now += 4 * MINUTE
        served.get(SLEEPER, "board")
        assert asked == [["draft", SLEEPER]]  # the first attempt saved nothing

        clock.now += MINUTE
        is_working = True
        served.get(SLEEPER, "board")
        assert len(asked) == 2

        clock.now += 10 * MINUTE
        served.get(SLEEPER, "board")
        assert len(asked) == 2  # now it is there

        clock.now += DAY
        served.get(SLEEPER, "board")
        assert len(asked) == 3

    boards = RecordingStore(RECORDINGS).load("draft_board", league_key=SLEEPER)
    assert [(board.slot, board.captured_at) for board in boards] == [
        ("D1:2026-08-24:0", T0.isoformat()),
        ("D1:2026-08-25:0", (T0 + 15 * MINUTE + DAY).isoformat())]


def test_a_snapshot_is_asked_for_again_after_the_clock_ran_ahead(
        leagues, pages, clock, watchers):
    clock.now = T0 + 30 * DAY
    with Served(leagues, pages) as served:
        served.get(SLEEPER, "board")
        clock.now = T0
        served.get(SLEEPER, "board")
        assert served.spawned == [["draft", SLEEPER]] * 2


def test_a_slow_snapshot_is_not_started_again(leagues, pages, clock, watchers):
    release, asked = threading.Event(), []

    def spawn(args):
        asked.append(args)
        return release.wait(5)

    with Served(leagues, pages, spawn=spawn) as served:
        for _ in range(3):
            served.client.get(f"/api/leagues/{SLEEPER}/board")
            served.recorder.drain()
            clock.now += 6 * MINUTE
        release.set()

    assert len(asked) == 1


def test_a_complete_board_fetches_the_final_picks(served, leagues, pages, clock, monkeypatch):
    leagues.put_credential(ProviderCredential(
        provider="espn", user_identifier="u", espn_s2="s2", swid="w", updated_at="now"))
    finished = []

    def finish_draft(store, league_key, draft_id, season, now, *, espn_credential):
        finished.append((league_key, draft_id, season, now, espn_credential().espn_s2))

    monkeypatch.setattr(web, "finish_draft", finish_draft)
    pages.board = {"draft_status": "complete", "is_mock": False}

    served.get(SLEEPER, "board")

    assert finished == [(SLEEPER, "D1", 2026, T0, "s2")]
    assert served.spawned == []
    assert not RECORDINGS.exists()


def test_auction_board_starts_one_bid_watcher(served, watchers):
    for page in ("board", "board/live", "board/live"):
        served.get(SLEEPER, page)
    assert [(w.draft_id, w.touches) for w in watchers] == [("D1", 2)]

    served.get(MOCK, "board/live")
    assert [w.draft_id for w in watchers] == ["D1", "D2"]


def test_a_watcher_that_ended_is_replaced(served, watchers):
    served.get(SLEEPER, "board/live")
    watchers[0].end.set()
    _wait_until(lambda: not _recorder_threads("recorder-bids"))

    served.get(SLEEPER, "board/live")

    assert [(w.draft_id, w.touches) for w in watchers] == [("D1", 0), ("D1", 0)]


def test_snake_and_espn_boards_start_none(served, pages, watchers):
    for league_key, draft_type in ((SNAKE, "snake"), (ESPN, "auction"), (DONE, "auction")):
        pages.board["format"] = draft_type
        for page in ("board", "board/live"):
            served.get(league_key, page)

    assert watchers == []


def test_the_board_knows_the_draft_type_better_than_the_stored_league(
        served, pages, watchers):
    # The stored type is from when the league was tracked, and drafts get switched.
    served.get(SNAKE, "board")
    served.get(SNAKE, "board/live")
    assert [(w.draft_id, w.touches) for w in watchers] == [("D3", 1)]

    pages.board["format"] = "snake"
    served.get(SLEEPER, "board")
    assert len(watchers) == 1


def test_a_board_that_just_completed_starts_none(served, pages, watchers, monkeypatch):
    monkeypatch.setattr(web, "finish_draft", lambda *args, **kwargs: None)
    pages.board = {"draft_status": "complete", "is_mock": False}

    served.get(SLEEPER, "board")

    assert watchers == []


# -- lineup and waivers -----------------------------------------------------

@pytest.mark.parametrize("page", ["lineup", "waivers"])
def test_same_lineup_twice_is_saved_once_and_a_change_is_saved(served, pages, clock, page):
    first = {"rows": [{"player_id": "p1", "value": 1.1, "team_name": "Invented Team"}]}
    second = {"rows": [{"player_id": "p2", "value": 1.1}]}
    for body in (first, first, second, first):
        setattr(pages, page, body)
        served.get(SLEEPER, page)
        clock.now += timedelta(microseconds=1)
    served.get(ESPN, page)

    rows = served.recorder.store.load(f"{page}_seen", league_key=SLEEPER)
    assert [r.payload["rows"][0]["player_id"] for r in rows] == ["p1", "p2", "p1"]
    assert [(r.slot, r.source, r.season) for r in rows[:2]] == [
        ("2026-08-25T01:00:00.000000+00:00", "app", 2026),
        ("2026-08-25T01:00:00.000002+00:00", "app", 2026)]
    assert len(served.recorder.store.load(f"{page}_seen", league_key=ESPN)) == 1


def test_mock_and_unknown_leagues_have_no_lineup_to_record(served):
    served.get(MOCK, "lineup")
    served.get("sleeper:removed:2026", "waivers")

    assert not RECORDINGS.exists()


# -- failures ---------------------------------------------------------------

class BrokenStore:
    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise OSError(28, "No space left on device, secret")
        return fail


def test_recorder_failure_does_not_affect_the_page(served, pages, watchers, caplog):
    served.recorder.store = BrokenStore()
    assert served.get(SLEEPER, "board").json() == pages.board
    assert served.get(SLEEPER, "lineup").json() == pages.lineup
    assert "OSError" in caplog.text and "secret" not in caplog.text
    # What does not need the store still happens.
    assert [w.draft_id for w in watchers] == ["D1"]

    del served.recorder.store
    pages.lineup = Response(b'{"secret', media_type="application/json")
    assert served.get(SLEEPER, "lineup").content == b'{"secret'
    pages.lineup = {"still": "working"}
    served.get(SLEEPER, "lineup")

    [row] = served.recorder.store.load("lineup_seen")
    assert row.payload == {"still": "working"}
    assert "secret" not in caplog.text


def test_a_recorder_that_cannot_start_or_stop_does_not_affect_the_app(idle, monkeypatch):
    def fail():
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(idle.recorder, "start", fail)
    monkeypatch.setattr(idle.recorder, "stop", fail)

    with idle:
        assert idle.client.get(f"/api/leagues/{SLEEPER}/lineup").status_code == 200


def test_a_full_queue_drops_pages_without_waiting(served, monkeypatch, caplog):
    entered, release, handled = threading.Event(), threading.Event(), []

    def handle(*item):
        handled.append(item)
        entered.set()
        release.wait(5)

    monkeypatch.setattr(served.recorder, "_handle", handle)
    served.recorder.observe(SLEEPER, "lineup", b"{}")
    assert entered.wait(5)
    for _ in range(101):
        served.recorder.observe(SLEEPER, "lineup", b"{}")

    assert len([r for r in caplog.records if r.name == "ffdo.recorder.web"]) == 1
    release.set()
    served.recorder.drain()
    assert len(handled) == 101


def test_the_queue_also_has_a_limit_in_bytes(idle, monkeypatch, caplog):
    monkeypatch.setattr(web, "_MAX_QUEUED", 10)
    for body in (b"123456", b"12345", b"1234"):
        idle.recorder.observe(SLEEPER, "board", body)

    assert len(caplog.records) == 1
    queued = idle.recorder._queue
    assert [queued.get()[2], queued.get()[2]] == [b"123456", b"1234"]

    idle.recorder.observe(SLEEPER, "board", b"1234567890")  # there is room again
    assert len(caplog.records) == 1


def test_a_lasting_failure_is_logged_once_a_minute(served, caplog, monkeypatch, watchers):
    served.recorder.store = BrokenStore()

    def logged():
        return [r.getMessage() for r in caplog.records if r.name == "ffdo.recorder.web"]

    for _ in range(3):
        served.get(SLEEPER, "board")
    first = logged()
    assert len(first) == len(set(first)) == 2  # the board and the snapshot

    monkeypatch.setattr(web, "_WARN_EVERY", 0)
    served.get(SLEEPER, "board")
    assert logged() == first * 2


# -- the loop ---------------------------------------------------------------

def test_tick_spawns_only_when_something_is_due(idle, leagues, clock, monkeypatch):
    seen, jobs, order = [], [], []
    monkeypatch.setattr(web, "save_league_settings", lambda *args: order.append("settings"))
    monkeypatch.setattr(web, "finish_drafts", lambda *args, **kwargs: order.append("drafts"))
    monkeypatch.setattr(idle.recorder, "_spawn", lambda args: order.append(args) or True)

    def check(store, tracked, now):
        seen.append((store, [league.league_key for league in tracked], now))
        return jobs

    monkeypatch.setattr(web, "check", check)
    idle.recorder.tick()
    assert order == ["settings", "drafts"]

    order.clear()
    jobs.append(_job())
    idle.recorder.tick()
    assert order == [["run"], "settings", "drafts"]  # a kickoff can't wait for the others
    assert seen[0] == (idle.recorder.store, [lg.league_key for lg in leagues.list()], T0)


def _fail(*args, **kwargs):
    raise RuntimeError("secret")


def test_each_step_of_a_tick_stands_alone(idle, monkeypatch, caplog):
    finished = []
    monkeypatch.setattr(web, "save_league_settings", _fail)
    monkeypatch.setattr(web, "finish_drafts", lambda *args, **kwargs: finished.append(args))
    monkeypatch.setattr(web, "check", _fail)
    idle.recorder.tick()
    # Something may be due, and the run looks for itself.
    assert len(finished) == 1 and idle.spawned == [["run"]]

    monkeypatch.setattr(web, "check", lambda *args: [_job()])
    monkeypatch.setattr(idle.recorder, "_spawn", _fail)
    idle.recorder.tick()
    assert len(finished) == 2

    monkeypatch.setattr(web, "finish_drafts", _fail)
    idle.recorder.tick()
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_loop_survives_a_failing_tick(leagues, pages, monkeypatch):
    served = Served(leagues, pages, check_every=0.001)
    ticks, enough = [], threading.Event()

    def tick():
        ticks.append(1)
        if len(ticks) == 3:
            enough.set()
        raise RuntimeError

    monkeypatch.setattr(served.recorder, "tick", tick)
    with served:
        assert enough.wait(5)


def test_a_failed_run_is_not_repeated_for_half_an_hour_unless_time_runs_out(
        idle, clock, monkeypatch):
    jobs, results = [_job()], [False, True, False]
    monkeypatch.setattr(web, "check", lambda *args: jobs)
    ran = []

    def spawn(args):
        ran.append(clock.now - T0)
        return results.pop(0) if results else True

    monkeypatch.setattr(idle.recorder, "_spawn", spawn)

    def tick(minutes):
        clock.now = T0 + minutes * MINUTE
        idle.recorder.tick()

    tick(0)
    jobs.append(_job(closes_in=70 * MINUTE))
    tick(9)
    assert ran == [0 * MINUTE]
    tick(10)  # an hour before it closes
    assert ran[1:] == [10 * MINUTE]
    jobs.pop()
    tick(11)  # that one went well, so there is nothing to wait for
    assert ran[2:] == [11 * MINUTE]
    tick(40)
    assert len(ran) == 3
    tick(41)
    assert ran[3:] == [41 * MINUTE]


def test_a_run_that_cannot_be_started_waits_as_well(idle, clock, monkeypatch):
    monkeypatch.setattr(web, "check", lambda *args: [_job()])
    tried = []

    def spawn(args):
        tried.append(args)
        raise OSError("no memory")

    monkeypatch.setattr(idle.recorder, "_spawn", spawn)
    idle.recorder.tick()
    clock.now += 5 * MINUTE
    idle.recorder.tick()

    assert len(tried) == 1


@pytest.mark.parametrize("name", ["board", "board/live"])
def test_no_run_starts_during_a_draft_unless_time_runs_out(
        served, clock, monkeypatch, watchers, name):
    jobs = [_job()]
    monkeypatch.setattr(web, "check", lambda *args: jobs)
    served.get(SLEEPER, name)

    def runs(minutes):
        clock.now = T0 + minutes * MINUTE
        served.spawned.clear()
        served.recorder.tick()
        return served.spawned == [["run"]]

    # The draft-day snapshot is not held back.
    assert served.spawned == ([["draft", SLEEPER]] if name == "board" else [])
    assert not runs(9)
    jobs.append(_job(closes_in=69 * MINUTE))
    assert runs(9)
    jobs.pop()
    assert runs(10)

    monkeypatch.setattr(web, "check", _fail)  # nothing is known to be urgent
    assert not runs(9)


def test_opening_a_finished_draft_holds_nothing_back(served, pages, monkeypatch):
    monkeypatch.setattr(web, "check", lambda *args: [_job()])
    monkeypatch.setattr(web, "finish_draft", lambda *args, **kwargs: None)
    pages.board = {"draft_status": "complete", "is_mock": False}
    served.get(SLEEPER, "board")
    served.get(DONE, "board/live")

    served.recorder.tick()

    assert served.spawned == [["run"]]


def test_league_settings_are_saved_when_they_change(idle, leagues, clock, monkeypatch):
    monkeypatch.setattr(web, "save_league_settings", save_league_settings)
    idle.recorder.tick()
    clock.now += 5 * MINUTE
    leagues.upsert(_league(SLEEPER, draft_status="complete", name="Renamed"))
    idle.recorder.tick()
    assert len(idle.recorder.store.load("league_settings")) == 5  # mocks included

    clock.now += 5 * MINUTE
    leagues.upsert(_league(SLEEPER, scoring_settings={"rec": 1.0}))
    idle.recorder.tick()

    first, second = idle.recorder.store.load("league_settings", league_key=SLEEPER)
    assert (first.source, first.season, first.captured_at) == ("app", 2026, T0.isoformat())
    assert first.payload == {
        "league_key": SLEEPER, "provider": "sleeper", "season": 2026, "format": "redraft",
        "format_override": None, "draft_type": "auction", "draft_id": "D1", "num_teams": 12,
        "budget": 200, "rounds": 13, "roster_positions": ["QB", "RB", "BN"],
        "scoring_settings": {"rec": 0.5}, "roster_id": 3, "is_mock": False}
    assert second.payload == first.payload | {"scoring_settings": {"rec": 1.0}}


def test_stopping_does_not_wait_for_a_slow_run(leagues, pages, monkeypatch):
    monkeypatch.setattr(web, "_STOP_WITHIN", 0.05)
    monkeypatch.setattr(web, "check", lambda *args: [_job()])
    entered, release = threading.Event(), threading.Event()

    def spawn(args):
        entered.set()
        return release.wait(5)

    try:
        with Served(leagues, pages, spawn=spawn) as served:
            assert entered.wait(5)
            started = time.monotonic()
            served.recorder.stop()
            assert time.monotonic() - started < 1
            assert not served.recorder.running
            assert all(thread.daemon for thread in _recorder_threads())
    finally:
        release.set()


def test_a_tick_ends_once_stopped(idle, monkeypatch):
    later = []
    monkeypatch.setattr(web, "save_league_settings", lambda *args: later.append(args))
    monkeypatch.setattr(web, "finish_drafts", lambda *args, **kwargs: later.append(args))

    def check(*args):
        idle.recorder.stop()
        return [_job()]

    monkeypatch.setattr(web, "check", check)
    idle.recorder.tick()

    assert idle.spawned == [] and later == []


def test_run_child_logs_only_how_it_ended(monkeypatch, caplog):
    calls = []
    ending = 0

    def run(command, **options):
        calls.append((command, options))
        if ending is None:
            raise subprocess.TimeoutExpired(command, options["timeout"], output=b"secret")
        return subprocess.CompletedProcess(command, ending)

    monkeypatch.setattr(subprocess, "run", run)
    assert web.run_child(["run"]) is True
    [(command, options)] = calls
    assert command == [sys.executable, "-m", "ffdo.recorder", "run"]
    assert options["timeout"] == 900
    # Its output could quote what it was working with, so it is not passed on.
    assert options["stdout"] == options["stderr"] == subprocess.DEVNULL
    assert caplog.records == []

    ending = 3
    assert web.run_child(["draft", "secret"]) is False
    ending = None
    assert web.run_child(["draft", "secret"]) is False
    first, second = [record.getMessage() for record in caplog.records]
    assert "exit code 3" in first and "15 minutes" in second
    assert "secret" not in caplog.text


# -- the page and the download ----------------------------------------------

def test_page_lists_saved_and_missed_and_escapes(idle, clock):
    store = idle.recorder.store
    for n in range(51):
        store.save("lineup_seen", f"slot-{n:02d}", "app", {"n": n}, league_key=SLEEPER,
                   captured_at=T0 - DAY + n * MINUTE)
    store.save("weekly_projections", "<script>1</script>", "sleeper", {}, captured_at=T0)
    store.note("waivers", "evening:x", "app", "<b>league</b>", "missed", "window closed",
               at=T0 - 13 * DAY)
    store.note("claims", "evening:y", "sleeper", SLEEPER, "failed", "<i>ReadTimeout</i>",
               at=T0 - DAY)
    store.note("claims", "evening:long-ago", "sleeper", SLEEPER, "failed", "old",
               at=T0 - 15 * DAY)

    response = idle.client.get("/recordings")
    page = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("text/html")
    assert "not running" in page
    assert "Last saved 2026-08-25 01:00 UTC" in page
    assert page.count("slot-") == 49 and "slot-01<" not in page  # the newest 50 in all
    for text in ("evening:x", "Missed", "evening:y", "Failed", "2026-08-12 01:00 UTC"):
        assert text in page
    assert "long-ago" not in page
    for escaped in ("&lt;script&gt;1", "&lt;b&gt;league", "&lt;i&gt;ReadTimeout"):
        assert escaped in page
    for raw in ("<script", "<b>", "<i>"):
        assert raw not in page
    link = page.index('href="/api/recordings/export"')
    assert all(link < page.index(text) for text in ("not running", "evening:x", "slot-50"))
    assert '<link rel="stylesheet" href="/app.css">' in page


def test_page_names_occasions_and_leagues_in_plain_words(idle):
    store = idle.recorder.store
    for kind, slot, league_key in (
        ("weekly_projections", "weekly:2026:w16:fri", ""),
        ("lineup", "weekly:2026:w16:2026-12-27T18:00Z", SLEEPER),
        ("waivers", "evening:2026-12-23", "espn:gone:2025"),
        ("season_projections", "season:2026-08-20", ""),
        ("season_projections", "draft:D1:2026-08-25", ""),
        ("draft_board", "D2:2026-08-21:12", "sleeper-mock:gone:2026"),
        ("draft_board", "D1:2026-08-24:1", SLEEPER),
        ("league_settings", "2026-08-25T01:00:00.000003+00:00", SLEEPER),
        ("lineup_seen", "2026-08-25T01:00:00.000002+00:00", SLEEPER),
        ("draft_picks", "D987", SLEEPER),
        ("weekly_projections", "weekly:2026:wx:fri", ""),
        ("waivers", "evening:2026-99-99", "odd-key"),
    ):
        store.save(kind, slot, "app", {"format": "snake"}, league_key=league_key)
    store.note("kickoffs", "kickoffs:2026:w07", "espn", "", "failed", "no kickoff times yet")

    page = idle.client.get("/recordings").text

    for words in ("Week 16, Friday", "Week 16, before the Dec 27 18:00 UTC games", "Dec 23",
                  "Aug 20", "Draft day, Aug 25", "Aug 21, after 12 picks", "Aug 24, after 1 pick ",
                  "Week 7", "League settings",
                  "Test League", "ESPN 2025", "Sleeper mock draft 2026",
                  "weekly:2026:wx:fri", "evening:2026-99-99", "odd-key"):
        assert words in page
    for raw in ("w16", "season:", "draft:", "D2:", "D987", "2026-08-25T", "kickoffs:", SLEEPER):
        assert raw not in page


@pytest.mark.parametrize("source, status, detail, words", [
    ("espn", "failed", "MissingCredentialError", "Connect ESPN again in the app"),
    ("espn", "failed", "HTTPStatusError 502", "ESPN answered with an error (502)"),
    ("sleeper", "failed", "RuntimeError 503", "Sleeper answered with an error (503)"),
    ("app", "failed", "HTTPStatusError 500", "This app answered with an error (500)"),
    ("espn", "failed", "ReadTimeout", "ESPN did not answer in time"),
    # What is left of any connection failure once the retries are used up.
    ("sleeper", "failed", "RuntimeError", "Sleeper could not be reached"),
    ("sleeper", "failed", "EmptySourceError", "Sleeper had nothing to give yet"),
    ("espn", "failed", "no kickoff times yet", "ESPN had nothing to give yet"),
    ("app", "missed", "window closed", "The time to save it passed"),
    ("espn", "missed", "no final picks within 120 days", "The time to save it passed"),
    ("app", "failed", "KeyError", "Something went wrong (KeyError)"),
])
def test_page_gives_the_reason_as_a_sentence(idle, source, status, detail, words):
    idle.recorder.store.note("waivers", "evening:2026-12-23", source, "", status, detail)

    page = idle.client.get("/recordings").text

    assert words in page
    assert detail in words or detail not in page


def test_page_works_without_the_league_store(leagues, pages):
    recorder = install(app := _fake_app(pages), _fail)
    recorder.store.save("waivers", "evening:2026-12-23", "app", {}, league_key=SLEEPER)

    page = TestClient(app).get("/recordings")

    assert page.status_code == 200
    assert "Sleeper 2026" in page.text


def test_page_with_no_file(idle):
    page = idle.client.get("/recordings")

    assert page.status_code == 200
    assert "Nothing recorded yet." in page.text
    assert not RECORDINGS.exists()


def test_page_says_when_the_recorder_runs(served):
    page = served.client.get("/recordings").text

    assert "The recorder is running." in page and "not running" not in page


def test_page_when_the_file_cannot_be_read(idle, monkeypatch):
    idle.recorder.store.save("waivers", "s", "app", {})
    idle.recorder.store = BrokenStore()

    page = idle.client.get("/recordings")

    assert page.status_code == 200
    assert "can't be read" in page.text and "Nothing recorded yet." not in page.text


def _failures(client):
    """The page's list of what went wrong, as text, or "" when there is none."""
    text = client.get("/recordings").text
    return text.partition("<h2>Went wrong</h2>")[2].partition("</ul>")[0]


def _full(*args, **kwargs):
    error = sqlite3.OperationalError("database or disk is full, secret")
    error.sqlite_errorcode = sqlite3.SQLITE_FULL
    raise error


@pytest.mark.parametrize("name, title", [
    ("board", "Draft advice"), ("lineup", "Lineup page you opened"),
    ("waivers", "Waiver page you opened")])
def test_page_shows_a_page_that_was_not_saved_until_one_is(
        served, pages, clock, monkeypatch, watchers, name, title):
    with monkeypatch.context() as patched:
        patched.setattr(served.recorder.store, "save", _full)
        served.get(SLEEPER, name)
    clock.now += 14 * DAY
    shown = _failures(served.client)
    for words in (title, "The device has no free space left", "Test League",
                  "2026-08-25 01:00 UTC"):
        assert words in shown
    assert "secret" not in shown

    served.get(ESPN, name)
    assert _failures(served.client) != ""  # another league's page brings nothing back
    served.get(SLEEPER, name)
    assert _failures(served.client) == ""


def test_a_failure_is_shown_for_fourteen_days(served, clock, monkeypatch):
    monkeypatch.setattr(served.recorder.store, "save", _full)
    served.get(SLEEPER, "lineup")
    clock.now += 14 * DAY + MINUTE

    assert _failures(served.client) == ""


def test_page_shows_failures_when_the_recordings_cannot_be_read_or_do_not_exist(served):
    assert "Nothing recorded yet." in served.client.get("/recordings").text
    served.recorder.failed("A reason", "run")
    assert "A reason" in _failures(served.client)

    served.recorder.store = BrokenStore()
    RECORDINGS.touch()
    assert "can't be read" in served.client.get("/recordings").text
    assert "A reason" in _failures(served.client)


def test_page_shows_skipped_pages_until_the_same_page_gets_through(idle, monkeypatch):
    monkeypatch.setattr(web, "_MAX_QUEUED", 10)
    monkeypatch.setattr(web, "_MAX_BODY", 20)
    idle.recorder.observe(SLEEPER, "lineup", b"12345678901")
    assert "Too much was waiting" in _failures(idle.client)
    idle.recorder.observe(SLEEPER, "waivers", b"1")
    assert _failures(idle.client).count("<li>") == 1
    idle.recorder.observe(SLEEPER, "lineup", b"1")
    assert _failures(idle.client) == ""

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"1" * 21})

    idle.recorder.running = True
    _call(web._Middleware(app, idle.recorder))
    shown = _failures(idle.client)
    assert "Lineup page you opened" in shown and "too large" in shown


def test_page_shows_a_failing_bid_watch_until_it_works(served, watchers):
    served.get(SLEEPER, "board/live")
    watchers[0].on_poll(httpx.ReadTimeout("https://example.test/secret"))
    shown = _failures(served.client)
    for words in ("Auction bids", "Sleeper did not answer in time", "Test League"):
        assert words in shown

    watchers[0].on_poll(None)
    assert _failures(served.client) == ""


def test_page_shows_a_run_that_failed_until_one_works(idle, clock, monkeypatch):
    monkeypatch.setattr(web, "check", lambda *args: [_job(closes_in=30 * MINUTE)])
    results = [False, True]
    monkeypatch.setattr(idle.recorder, "_spawn", lambda args: results.pop(0))

    idle.recorder.tick()
    shown = _failures(idle.client)
    assert "Scheduled recordings" in shown and "stopped early or took too long" in shown

    idle.recorder.tick()
    assert _failures(idle.client) == ""


def test_page_shows_a_failed_draft_day_snapshot(leagues, pages, clock, watchers):
    results = [False, True]
    with Served(leagues, pages, spawn=lambda args: results.pop(0)) as served:
        served.get(SLEEPER, "board")
        assert "Draft-day projections" in _failures(served.client)
        clock.now += 6 * MINUTE
        served.get(SLEEPER, "board")
        assert _failures(served.client) == ""


def test_page_shows_a_failing_check_and_failing_settings_until_they_work(idle, monkeypatch):
    with monkeypatch.context() as patched:
        patched.setattr(web, "check", _fail)
        patched.setattr(web, "save_league_settings", _fail)
        idle.recorder.tick()
    shown = _failures(idle.client)
    assert "Looking up what is due" in shown and "League settings" in shown
    assert "secret" not in shown

    idle.recorder.tick()
    assert _failures(idle.client) == ""


def test_the_words_for_a_failure_name_the_cause():
    locked = sqlite3.OperationalError()
    locked.sqlite_errorcode = sqlite3.SQLITE_BUSY
    for error, words in (
        (OSError(errno.ENOSPC, "secret"), "The device has no free space left"),
        (locked, "The recordings file was busy"),
        (sqlite3.OperationalError("secret"), "The recordings file could not be read or written"),
        (KeyError("secret"), "Something went wrong (KeyError)"),
    ):
        assert page.explain(error) == words


def test_page_names_damaged_files_that_were_set_aside(idle):
    assert "damaged" not in idle.client.get("/recordings").text
    RECORDINGS.parent.mkdir(exist_ok=True)
    aside = RECORDINGS.with_name("recordings.corrupt-20260901T000000.sqlite")
    aside.touch()

    text = idle.client.get("/recordings").text

    assert "damaged" in text and "season so far" in text and aside.name in text
    assert str(RECORDINGS.parent.resolve()) not in text


def test_page_tells_how_much_of_each_auction_was_saved(idle, leagues):
    store = idle.recorder.store
    for key, draft_id in ((SLEEPER, "D1"), (MOCK, "D2")):
        save_board(store, leagues.get(key),
                   {**Pages().board, "picks_made": 1}, T0)
    for minute in range(2):
        store.add_bid("D1", player_id="p1", amount=1, offering_slot=1, nominating_slot=1,
                      passed_slots=[], seen_at=T0 + minute * MINUTE)
    store.add_bid("D9", player_id="p1", amount=1, offering_slot=1, nominating_slot=1,
                  passed_slots=[], seen_at=T0)

    text = idle.client.get("/recordings").text
    shown = text.partition("<h2>Auction bids</h2>")[2].partition("</ul>")[0]

    rows = shown.split("<li>")[1:]
    assert len(rows) == 3
    assert "No bids were saved, although the board was open" in rows[0]
    assert "2 bids saved" in rows[1] and "last one 2026-08-25 01:01 UTC" in rows[1]
    assert "Draft D9" in rows[2] and "1 bid saved" in rows[2]


@pytest.fixture
def temp_folder(tmp_path, monkeypatch):
    """The folder for temporary files, which should be empty after a download."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_export_downloads_a_zip_and_cleans_up(idle, clock, temp_folder):
    idle.recorder.store.save("waivers", "s", "app", {"a": 1})

    response = idle.client.get("/api/recordings/export")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        'attachment; filename="ffdo-recordings-2026-08-25.zip"')
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "recordings.sqlite" in archive.namelist()
        assert SLEEPER in archive.read("leagues.json").decode()
    assert list(temp_folder.iterdir()) == []


def test_export_with_no_file_creates_none(idle, temp_folder):
    assert idle.client.get("/api/recordings/export").status_code == 200

    assert not RECORDINGS.exists()


def test_export_cleans_up_when_the_client_leaves_or_building_fails(
        idle, temp_folder, monkeypatch):
    async def send(message):
        if message["type"] == "http.response.body":
            assert list(temp_folder.iterdir()) != []
            raise OSError("client disconnected")

    async def receive():
        return {"type": "http.disconnect"}

    scope = {"type": "http", "method": "GET", "path": "/api/recordings/export",
             "query_string": b"", "headers": []}
    with pytest.raises(OSError, match="client disconnected"):
        asyncio.run(idle.app(scope, receive, send))
    assert list(temp_folder.iterdir()) == []

    monkeypatch.setattr(web, "build_export", _fail)
    with pytest.raises(RuntimeError):
        idle.client.get("/api/recordings/export")
    assert list(temp_folder.iterdir()) == []


def test_installing_twice_keeps_the_first_recorder(leagues, pages):
    with Served(leagues, pages) as served:
        assert install(served.app, lambda: leagues) is served.recorder
        assert len(_recorder_threads("recorder-loop")) == 1
    assert len(served.app.user_middleware) == 1


def test_real_app_accepts_the_hook(real_app):
    install(real_app, lambda: app_mod._STORE)
    client = TestClient(real_app)

    for path in ("/healthz", "/recordings", "/"):
        assert client.get(path).status_code == 200
    assert "Nothing recorded yet." in client.get("/recordings").text


def test_create_app_installs_the_recorder(monkeypatch):
    calls = []
    monkeypatch.setattr("ffdo.recorder.install", lambda app, leagues: calls.append((app, leagues)))
    app = app_mod.create_app()

    [(hooked, leagues)] = calls
    assert hooked is app
    # Asked for each time, so it follows a store that is replaced later.
    monkeypatch.setattr(app_mod, "_STORE", replacement := object())
    assert leagues() is replacement


def test_created_app_serves_the_recordings_page():
    client = TestClient(app_mod.create_app())

    assert "Nothing recorded yet." in client.get("/recordings").text
    assert client.get("/").status_code == 200
    assert _recorder_threads("recorder-loop") == []  # only a running server records
