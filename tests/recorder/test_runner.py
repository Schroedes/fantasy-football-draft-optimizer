from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from ffdo.domain.models import TrackedLeague
from ffdo.recorder import sources
from ffdo.recorder.runner import check, run, snapshot_for_draft
from ffdo.recorder.store import RecordingStore


def _utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


KICKOFF = _utc(2026, 12, 27, 18, 0)
OPEN = KICKOFF - timedelta(minutes=50)  # inside the window before KICKOFF
SLOT = "weekly:2026:w16:2026-12-27T18:00Z"
EVENING = _utc(2026, 12, 24, 3, 0)
MINUTE = timedelta(minutes=1)


def _league(key="sleeper:L1:2026", **overrides):
    provider, league_id, season = key.split(":")
    base = dict(
        league_key=key, provider=provider, provider_league_id=league_id,
        season=int(season), name="Test League", user_id="U1", roster_id=3,
        draft_id="D1", draft_type="auction", draft_status="complete",
        num_teams=12, budget=200, rounds=13, roster_positions=("QB", "RB", "BN"),
        scoring_settings={"rec": 0.5}, fmt="redraft", format_override=None,
        raw_settings={}, is_mock=False, tracked_at="2026-09-02T00:00:00+00:00",
        last_refreshed_at="2026-09-02T00:00:00+00:00",
    )
    return TrackedLeague(**{**base, **overrides})


SLEEPER, ESPN = _league(), _league("espn:77:2026")


class Feeds:
    """Stands in for the sources. Set an attribute to an exception to break that feed."""

    def __init__(self):
        self.calls = []
        self.nfl_state = {"season": 2026, "week": 16, "season_type": "regular",
                          "season_start_date": "2026-09-09"}
        self.kickoffs = {15: [], 16: [KICKOFF]}
        self.sleeper_season = self.sleeper_week = {"players": ["sleeper"]}
        self.espn_season = self.espn_week = {"players": ["espn"]}
        self.claims = {"weeks": {}}

    def answer(self, name, args):
        self.calls.append((name, *args))
        value = getattr(self, name)
        if name == "kickoffs" and isinstance(value, dict):
            value = value[args[1]]
        if isinstance(value, Exception):
            raise value
        return value

    def called(self, name):
        return [call[1:] for call in self.calls if call[0] == name]


@pytest.fixture
def feeds(monkeypatch):
    feeds = Feeds()
    for name in ("nfl_state", "kickoffs", "sleeper_season", "sleeper_week",
                 "espn_season", "espn_week", "claims"):
        monkeypatch.setattr(sources, name, lambda *args, _name=name: feeds.answer(_name, args))
    return feeds


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "recordings.sqlite"


def _store(path, started=_utc(2026, 8, 1)):
    """A store that was first started at `started`."""
    store = RecordingStore(path)
    store.started_at  # creates the file
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE meta SET value = ? WHERE key = 'started_at'", (started.isoformat(),))
    return store


@pytest.fixture
def store(path):
    return _store(path)


class Advise:
    def __init__(self, broken=()):
        self.requests = []
        self.broken = broken

    def __call__(self, requests):
        self.requests.append(requests)
        return {(key, page): RuntimeError("status 502") if key in self.broken
                else {"page": page, "league": key} for key, page in requests}


def _run(store, jobs, at, advise=None, leagues=(SLEEPER, ESPN)):
    return run(store, leagues, jobs, advise=advise or Advise(), now=lambda: at)


def _keys(jobs):
    return [(job.kind, job.source, job.league_key) for job in jobs]


def _saved(store, kind=None):
    return [(r.kind, r.slot, r.source, r.league_key) for r in store.load(kind)]


def _missed(store):
    return {(p.kind, p.slot, p.source, p.league_key)
            for p in store.problems() if p.status == "missed"}


def _failed(store):
    return {(p.source, p.league_key, p.detail)
            for p in store.problems() if p.status == "failed"}


def _http_error(status):
    request = httpx.Request("GET", "https://example.test/secret")
    return httpx.HTTPStatusError("body text", request=request,
                                 response=httpx.Response(status, request=request))


# -- what is due ------------------------------------------------------------

def test_open_kickoff_window_yields_both_sources_and_each_league(store, feeds):
    jobs = check(store, [SLEEPER, ESPN], OPEN)

    assert {job.slot.name for job in jobs} == {SLOT}
    assert _keys(jobs) == [
        ("weekly_projections", "sleeper", ""), ("weekly_projections", "espn", ""),
        ("lineup", "app", SLEEPER.league_key), ("lineup", "app", ESPN.league_key)]


def test_evening_yields_waivers_for_each_league_and_claims_for_sleeper(store, feeds):
    jobs = check(store, [SLEEPER, ESPN], EVENING)

    assert _keys(jobs) == [
        ("waivers", "app", SLEEPER.league_key), ("waivers", "app", ESPN.league_key),
        ("claims", "sleeper", SLEEPER.league_key)]


def test_only_active_leagues_get_league_jobs(store, feeds):
    inactive = [_league("sleeper:M:2026", is_mock=True), _league("sleeper:OLD:2025"),
                _league("sleeper:WATCH:2026", roster_id=None)]
    stale = _league("sleeper:STALE:2026", draft_status="pre_draft")

    jobs = check(store, [*inactive, stale], OPEN)

    assert [job.league_key for job in jobs if job.league_key] == [stale.league_key]


def test_a_window_closes_at_kickoff(store, feeds):
    assert check(store, [], KICKOFF - timedelta(seconds=1)) != []
    assert check(store, [], KICKOFF) == []


def test_state_and_kickoffs_are_fetched_hourly_when_no_game_is_near(store, feeds):
    wednesday = _utc(2026, 12, 23, 12)
    check(store, [], wednesday)
    check(store, [], wednesday + 59 * MINUTE)
    assert feeds.called("nfl_state") == [()]
    assert feeds.called("kickoffs").count((2026, 16)) == 1

    check(store, [], wednesday + 60 * MINUTE)
    assert feeds.called("nfl_state") == [(), ()]
    assert feeds.called("kickoffs").count((2026, 16)) == 2


def test_kickoffs_are_never_fetched_for_week_zero(store, feeds):
    feeds.nfl_state["week"] = 1
    feeds.kickoffs = {1: [_utc(2026, 9, 11, 0, 20)]}

    check(store, [], _utc(2026, 9, 10))

    assert feeds.called("kickoffs") == [(2026, 1)]


# -- saving -----------------------------------------------------------------

def test_run_saves_everything_and_a_second_check_is_empty(store, feeds):
    advise = Advise()
    jobs = check(store, [SLEEPER, ESPN], OPEN)

    assert _run(store, jobs, OPEN, advise) == 4

    assert check(store, [SLEEPER, ESPN], OPEN + MINUTE) == []
    assert _saved(store) == [
        ("weekly_projections", SLOT, "sleeper", ""), ("weekly_projections", SLOT, "espn", ""),
        ("lineup", SLOT, "app", SLEEPER.league_key), ("lineup", SLOT, "app", ESPN.league_key)]
    recording = store.load("lineup", league_key=ESPN.league_key)[0]
    assert recording.payload == {"page": "lineup", "league": ESPN.league_key}
    assert (recording.season, recording.week) == (2026, 16)
    assert recording.captured_at == OPEN.isoformat()
    assert store.load("weekly_projections", source="espn")[0].payload == {"players": ["espn"]}
    assert feeds.called("sleeper_week") == feeds.called("espn_week") == [(2026, 16)]
    assert advise.requests == [[(SLEEPER.league_key, "lineup"), (ESPN.league_key, "lineup")]]


def test_projections_are_saved_before_advice_is_asked_for(store, feeds):
    jobs = check(store, [SLEEPER], OPEN)
    before = []

    def advise(requests):
        before.extend(_saved(store))
        return Advise()(requests)

    _run(store, list(reversed(jobs)), OPEN, advise)

    assert len(before) == 2


def test_claims_cover_this_week_and_the_one_before(store, feeds):
    _run(store, check(store, [SLEEPER], EVENING), EVENING)

    assert feeds.called("claims") == [("L1", [15, 16])]
    assert _saved(store, "claims") == [
        ("claims", "evening:2026-12-24", "sleeper", SLEEPER.league_key)]


def test_claims_in_week_one_do_not_ask_for_week_zero(store, feeds):
    feeds.nfl_state["week"] = 1
    feeds.kickoffs = {1: [_utc(2026, 9, 11, 0, 20)]}
    at = _utc(2026, 9, 11, 3)

    _run(store, check(store, [SLEEPER], at), at)

    assert feeds.called("claims") == [("L1", [1])]


# -- failures ---------------------------------------------------------------

def test_one_source_down_keeps_the_other_and_is_retried_after_five_minutes(store, feeds):
    feeds.espn_week = _http_error(503)

    assert _run(store, check(store, [], OPEN), OPEN) == 1

    assert _saved(store) == [("weekly_projections", SLOT, "sleeper", "")]
    assert check(store, [], OPEN + 4 * MINUTE) == []
    assert _keys(check(store, [], OPEN + 5 * MINUTE)) == [("weekly_projections", "espn", "")]


def test_a_failure_in_a_long_window_is_retried_after_thirty_minutes(store, feeds):
    feeds.claims = _http_error(503)
    _run(store, check(store, [SLEEPER], EVENING), EVENING)

    assert check(store, [SLEEPER], EVENING + 29 * MINUTE) == []
    assert _keys(check(store, [SLEEPER], EVENING + 30 * MINUTE)) == [
        ("claims", "sleeper", SLEEPER.league_key)]


def test_empty_source_is_retried_not_saved(store, feeds):
    feeds.sleeper_season = sources.EmptySourceError("nothing")
    feeds.espn_season = _http_error(404)
    at = _utc(2027, 8, 20, 17)

    assert _run(store, check(store, [], at), at) == 0

    assert store.load() == []
    assert _keys(check(store, [], at + 30 * MINUTE)) == [
        ("season_projections", "sleeper", ""), ("season_projections", "espn", "")]


def test_failure_note_has_no_url_or_message_text(store, feeds):
    feeds.sleeper_week = _http_error(404)
    retried = RuntimeError("GET https://example.test/secret failed")
    retried.__cause__ = _http_error(503)
    feeds.espn_week = retried

    _run(store, check(store, [SLEEPER], OPEN), OPEN, Advise(broken=[SLEEPER.league_key]))

    assert _failed(store) == {
        ("sleeper", "", "HTTPStatusError 404"), ("espn", "", "RuntimeError 503"),
        ("app", SLEEPER.league_key, "RuntimeError")}


def test_one_leagues_broken_page_does_not_affect_the_other(store, feeds):
    _run(store, check(store, [SLEEPER, ESPN], OPEN), OPEN, Advise(broken=[SLEEPER.league_key]))

    assert _saved(store, "lineup") == [("lineup", SLOT, "app", ESPN.league_key)]


def test_advice_failing_altogether_is_noted_for_each_league(store, feeds):
    def advise(requests):
        raise AttributeError("no ledger")

    assert _run(store, check(store, [SLEEPER, ESPN], OPEN), OPEN, advise) == 2
    assert _failed(store) == {("app", SLEEPER.league_key, "AttributeError"),
                              ("app", ESPN.league_key, "AttributeError")}


def test_a_store_that_cannot_take_notes_does_not_stop_the_other_jobs(store, feeds, monkeypatch):
    feeds.sleeper_week = _http_error(503)
    jobs = check(store, [], OPEN)

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "note", locked)

    assert _run(store, jobs, OPEN) == 1


def test_state_down_in_august_still_records_the_season_snapshot(store, feeds):
    feeds.nfl_state = _http_error(503)
    at = _utc(2027, 8, 15, 1)

    assert _run(store, check(store, [], at), at) == 2

    assert _saved(store) == [("season_projections", "season:2027-08-14", "sleeper", ""),
                             ("season_projections", "season:2027-08-14", "espn", "")]
    assert feeds.called("sleeper_season") == feeds.called("espn_season") == [(2027,)]


def test_state_down_from_tuesday_to_saturday_still_records_thursday_night(store, feeds):
    """The saved state is from the week before; the calendar still finds this one."""
    thursday = _utc(2026, 12, 25, 1, 15)
    feeds.nfl_state["week"] = 15
    feeds.kickoffs = {14: [], 15: [_utc(2026, 12, 20, 18)], 16: [thursday, KICKOFF]}
    check(store, [], _utc(2026, 12, 21, 12))
    feeds.nfl_state = _http_error(503)

    for hours in range(0, 24 * 5):
        at = _utc(2026, 12, 22, 8, 30) + timedelta(hours=hours)
        _run(store, check(store, [], at), at)

    assert len(store.load(slot="weekly:2026:w16:2026-12-25T01:15Z")) == 2
    assert len(store.load(slot="weekly:2026:w16:fri")) == 2


def test_state_down_in_september_does_not_invent_missed_season_days(store, feeds):
    feeds.nfl_state = {"season": 2027, "week": 1, "season_type": "regular",
                       "season_start_date": "2027-09-09"}
    feeds.kickoffs = {week: [_utc(2027, 9, 12, 17)] for week in range(1, 5)}
    check(store, [], _utc(2027, 9, 14, 17))
    feeds.nfl_state = _http_error(503)

    for day in range(15, 31):
        check(store, [], _utc(2027, 9, day, 17))

    missed = {key[1] for key in _missed(store) if key[1].startswith("season:")}
    assert "season:2027-09-08" in missed
    assert max(missed) == "season:2027-09-08"


def test_pre_all_through_opening_weekend_still_records_it(store, feeds):
    feeds.nfl_state |= {"season_type": "pre", "week": 4}
    sunday, monday = _utc(2026, 9, 13, 17), _utc(2026, 9, 15, 0, 15)
    feeds.kickoffs = {1: [_utc(2026, 9, 10, 0, 20), sunday, monday]}

    for at in (_utc(2026, 9, 11, 18), sunday - 30 * MINUTE, monday - 30 * MINUTE):
        _run(store, check(store, [], at), at)

    assert [r.slot for r in store.load("weekly_projections", source="espn")] == [
        "weekly:2026:w01:fri", "weekly:2026:w01:2026-09-13T17:00Z",
        "weekly:2026:w01:2026-09-15T00:15Z"]


@pytest.mark.parametrize("answer", [_http_error(503), {15: [], 16: []}], ids=["error", "empty"])
def test_scoreboard_down_uses_the_last_known_kickoffs(store, feeds, answer):
    check(store, [], KICKOFF - timedelta(days=5))
    feeds.kickoffs = answer

    assert {job.slot.name for job in check(store, [], OPEN)} == {SLOT}


def test_a_clock_that_ran_ahead_does_not_stop_the_recorder(store, feeds):
    """Right after a restart, the device can have the wrong time for a while."""
    now = OPEN - timedelta(days=28)
    feeds.kickoffs = {11: [], 12: [KICKOFF - timedelta(days=28)], 15: [], 16: [KICKOFF]}
    feeds.sleeper_week = _http_error(503)
    assert _run(store, check(store, [], OPEN), OPEN) == 1  # four weeks ahead
    feeds.calls.clear()

    jobs = check(store, [], now)

    assert feeds.called("nfl_state") == [()]
    assert {job.slot.name for job in jobs} == {"weekly:2026:w12:2026-11-29T18:00Z"}

    # When that time really comes, what went wrong then is tried at once.
    assert _keys(check(store, [], OPEN - MINUTE)) == [("weekly_projections", "sleeper", "")]


def test_a_miss_noted_by_a_clock_that_ran_ahead_is_still_recorded(store, feeds):
    check(store, [], KICKOFF + MINUTE)
    assert SLOT in {key[1] for key in _missed(store)}

    assert _run(store, check(store, [], OPEN), OPEN) == 2

    assert SLOT not in {p.slot for p in store.problems()}


def test_a_state_from_the_future_is_no_excuse_for_an_outage(store, feeds):
    check(store, [], OPEN + timedelta(days=30))
    feeds.nfl_state = _http_error(503)

    check(store, [], OPEN)

    assert "nfl_state" in {p.kind for p in store.problems()}


# -- misses -----------------------------------------------------------------

def test_closed_window_is_marked_missed_and_never_filled(store, feeds):
    stale = check(store, [SLEEPER], OPEN)
    after = KICKOFF + MINUTE

    assert check(store, [SLEEPER], after) == []
    assert _run(store, stale, after) == 0

    assert _saved(store) == []
    assert {key for key in _missed(store) if key[1] == SLOT} == {
        ("weekly_projections", SLOT, "sleeper", ""), ("weekly_projections", SLOT, "espn", ""),
        ("lineup", SLOT, "app", SLEEPER.league_key)}
    assert feeds.called("sleeper_week") == []


def test_numbers_that_arrive_after_the_window_closed_are_not_saved(store, feeds, monkeypatch):
    """The fetch began in time but ended after kickoff."""
    jobs = check(store, [SLEEPER], OPEN)
    clock = [OPEN]

    def slow_week(season, week):
        clock[0] = KICKOFF
        return {"players": ["late"]}

    def slow_advise(requests):
        clock[0] = KICKOFF
        return Advise()(requests)

    monkeypatch.setattr(sources, "sleeper_week", slow_week)
    assert run(store, [SLEEPER], jobs[:1], advise=Advise(), now=lambda: clock[0]) == 0
    clock[0] = OPEN
    assert run(store, [SLEEPER], jobs[2:], advise=slow_advise, now=lambda: clock[0]) == 0
    assert store.load() == []


def test_a_miss_keeps_the_time_it_was_noticed(store, feeds):
    check(store, [], KICKOFF + MINUTE)
    noticed = store.problem("weekly_projections", SLOT, "espn").updated_at

    check(store, [], KICKOFF + 6 * MINUTE)

    assert store.problem("weekly_projections", SLOT, "espn").updated_at == noticed


def test_windows_before_first_start_are_not_missed(path, feeds):
    store = _store(path, started=OPEN)  # after this window opened

    check(store, [SLEEPER], KICKOFF + MINUTE)

    assert _missed(store) == set()


def test_newly_tracked_league_has_no_missed_history(store, feeds):
    new = _league("sleeper:NEW:2026", tracked_at=OPEN.isoformat())
    assert new.league_key in {job.league_key for job in check(store, [new], OPEN)}

    check(store, [new, SLEEPER], KICKOFF + MINUTE)

    assert {key[3] for key in _missed(store)} == {"", SLEEPER.league_key}


def test_moved_kickoff_uses_the_new_time_without_a_miss(store, feeds):
    check(store, [], KICKOFF - timedelta(hours=5))
    moved = KICKOFF + timedelta(hours=3)
    feeds.kickoffs = {15: [], 16: [moved]}

    assert check(store, [], OPEN) == []
    jobs = check(store, [], moved - 30 * MINUTE)

    assert {job.slot.name for job in jobs} == {"weekly:2026:w16:2026-12-27T21:00Z"}
    assert SLOT not in {key[1] for key in _missed(store)}


def test_a_game_moved_just_before_its_window_is_captured_only_at_the_new_time(store, feeds):
    old_opens = KICKOFF - 60 * MINUTE
    moved = KICKOFF + 40 * MINUTE

    at = old_opens - 30 * MINUTE
    while at < moved + 10 * MINUTE:
        if at >= old_opens - 20 * MINUTE:
            feeds.kickoffs = {15: [], 16: [moved]}
        _run(store, check(store, [], at), at)
        at += 5 * MINUTE

    assert {r.slot for r in store.load()} == {"weekly:2026:w16:2026-12-27T18:40Z"}
    assert SLOT not in {p.slot for p in store.problems()}


@pytest.mark.parametrize(("ahead", "refetched"), [
    (66, False), (65, True), (0, True), (-60, True), (-61, False)])
def test_kickoffs_are_refetched_after_five_minutes_near_a_kickoff(
        store, feeds, ahead, refetched):
    at = KICKOFF - ahead * MINUTE
    check(store, [], at - 5 * MINUTE)
    feeds.calls.clear()

    check(store, [], at)

    assert ((2026, 16) in feeds.called("kickoffs")) is refetched


def test_a_move_noticed_just_after_the_old_time_is_not_a_miss(store, feeds):
    """The device was off from before the move until after the old kickoff."""
    check(store, [], OPEN)
    feeds.kickoffs = {15: [], 16: [KICKOFF + timedelta(hours=3)]}

    check(store, [], KICKOFF + 6 * MINUTE)

    assert SLOT not in {key[1] for key in _missed(store)}


def test_kickoffs_are_not_refetched_within_five_minutes(store, feeds):
    check(store, [], OPEN)
    feeds.calls.clear()

    check(store, [], OPEN + 4 * MINUTE)

    assert (2026, 16) not in feeds.called("kickoffs")


# -- feeds that leave nothing to go on ----------------------------------------

def _feed_problems(store):
    return [(p.kind, p.slot, p.source, p.league_key, p.status, p.detail)
            for p in store.problems() if p.kind in ("nfl_state", "kickoffs")]


def test_having_no_state_at_all_is_a_problem_until_it_arrives(store, feeds):
    good, feeds.nfl_state = feeds.nfl_state, _http_error(503)
    check(store, [], OPEN)
    assert _feed_problems(store) == [
        ("nfl_state", "nfl_state", "sleeper", "", "failed", "HTTPStatusError 503")]

    feeds.nfl_state = good
    check(store, [], OPEN + 5 * MINUTE)
    assert _feed_problems(store) == []


_THREE_WEEKS = {14: [KICKOFF - timedelta(days=14)], 15: [KICKOFF - timedelta(days=7)],
                16: [KICKOFF]}


def test_a_state_outage_is_a_problem_once_the_copy_is_a_day_old(store, feeds):
    feeds.kickoffs = _THREE_WEEKS
    monday = _utc(2026, 12, 21, 12)
    check(store, [], monday)
    good, feeds.nfl_state = feeds.nfl_state, _http_error(503)

    check(store, [], monday + timedelta(hours=24))
    assert _feed_problems(store) == []

    check(store, [], monday + timedelta(hours=24, minutes=1))
    assert [problem[0] for problem in _feed_problems(store)] == ["nfl_state"]

    feeds.nfl_state = good
    check(store, [], monday + timedelta(hours=25))
    assert _feed_problems(store) == []


def test_an_old_state_keeps_producing_slots_while_the_problem_shows(store, feeds):
    feeds.kickoffs = _THREE_WEEKS
    check(store, [], OPEN - timedelta(days=7))
    feeds.nfl_state = _http_error(503)

    jobs = check(store, [], OPEN)

    assert {job.slot.name for job in jobs} == {SLOT}
    assert _feed_problems(store) == [
        ("nfl_state", "nfl_state", "sleeper", "", "failed", "HTTPStatusError 503")]


def test_a_feed_that_broke_in_the_off_season_is_a_problem(store, feeds):
    feeds.nfl_state["season_type"] = "post"
    check(store, [], _utc(2027, 2, 1))
    feeds.nfl_state = _http_error(503)

    check(store, [], _utc(2027, 9, 12, 16, 30))

    assert [problem[0] for problem in _feed_problems(store)] == ["nfl_state"]


def test_a_fresh_state_leaves_the_problem_as_it_is(store, feeds):
    check(store, [], OPEN)
    store.note("nfl_state", "nfl_state", "sleeper", "", "failed", "x")

    check(store, [], OPEN + 5 * MINUTE)

    assert len(_feed_problems(store)) == 1


def test_a_cache_that_cannot_be_written_does_not_stop_the_check(
        store, feeds, monkeypatch, caplog):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "cache_put", locked)

    assert {job.slot.name for job in check(store, [], OPEN)} == {SLOT}
    assert _feed_problems(store) == []
    assert "nfl_state: OperationalError" in caplog.text


def test_having_no_kickoffs_for_this_week_is_a_problem_until_they_arrive(store, feeds):
    good, feeds.kickoffs = feeds.kickoffs, _http_error(503)
    wednesday = _utc(2026, 12, 23)
    check(store, [], wednesday)
    assert _feed_problems(store) == [
        ("kickoffs", "kickoffs:2026:w16", "espn", "", "failed", "HTTPStatusError 503")]

    feeds.kickoffs = good
    check(store, [], wednesday + 5 * MINUTE)
    assert _feed_problems(store) == []


def test_undecided_kickoffs_are_a_problem_only_from_friday(store, feeds):
    feeds.kickoffs = {15: [], 16: []}
    friday = _utc(2026, 12, 25, 17)

    check(store, [], friday - MINUTE)
    assert _feed_problems(store) == []

    check(store, [], friday)
    [problem] = _feed_problems(store)
    assert problem[:5] == ("kickoffs", "kickoffs:2026:w16", "espn", "", "failed")


def test_an_undecided_answer_clears_an_earlier_outage(store, feeds):
    feeds.kickoffs = _http_error(503)
    check(store, [], _utc(2026, 12, 23))
    feeds.kickoffs = {15: [], 16: []}

    check(store, [], _utc(2026, 12, 23, 1))

    assert _feed_problems(store) == []


def test_a_miss_that_cannot_be_noted_does_not_stop_the_check(store, feeds, monkeypatch, caplog):
    second = KICKOFF + 30 * MINUTE
    feeds.kickoffs = {15: [], 16: [KICKOFF, second]}

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "note", locked)

    jobs = check(store, [], KICKOFF + MINUTE)

    assert {job.slot.name for job in jobs} == {"weekly:2026:w16:2026-12-27T18:30Z"}
    assert "OperationalError" in caplog.text


def test_restart_mid_window_resumes_without_duplicates(path, feeds):
    feeds.espn_week = _http_error(503)
    first = _store(path)
    _run(first, check(first, [SLEEPER], OPEN), OPEN)
    feeds.espn_week = {"players": ["espn"]}

    again = RecordingStore(path)
    later = OPEN + 10 * MINUTE
    jobs = check(again, [SLEEPER], later)

    assert _keys(jobs) == [("weekly_projections", "espn", "")]
    assert _run(again, jobs, later) == 1
    assert len(again.load()) == 3
    assert feeds.called("sleeper_week") == [(2026, 16)]


# -- draft day --------------------------------------------------------------

def test_draft_snapshot_is_once_per_recording_day(store, feeds):
    evening = _utc(2026, 8, 23, 1)

    assert snapshot_for_draft(store, SLEEPER, evening) == 2
    assert snapshot_for_draft(store, SLEEPER, evening + timedelta(hours=3)) == 0
    assert feeds.called("sleeper_season") == feeds.called("espn_season") == [(2026,)]
    assert snapshot_for_draft(store, SLEEPER, evening + timedelta(days=1)) == 2

    assert _saved(store)[:2] == [
        ("season_projections", "draft:D1:2026-08-22", "sleeper", ""),
        ("season_projections", "draft:D1:2026-08-22", "espn", "")]


def test_draft_snapshot_fetches_only_the_source_it_lacks(store, feeds):
    at = _utc(2026, 8, 23, 1)
    feeds.espn_season = _http_error(503)
    assert snapshot_for_draft(store, SLEEPER, at) == 1
    assert _failed(store) == {("espn", "", "HTTPStatusError 503")}
    feeds.espn_season = {"players": ["espn"]}

    assert snapshot_for_draft(store, SLEEPER, at + MINUTE) == 1

    assert feeds.called("sleeper_season") == [(2026,)]
    assert store.problems() == []
