"""Decides which recordings are due, and makes them.

Every job stands alone: one that fails is noted and retried while its slot is
open, and the others go ahead. Nothing is saved once its slot has closed.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ffdo.domain.models import TrackedLeague
from ffdo.recorder import sources
from ffdo.recorder.schedule import Slot, current_week, recording_day, slots, week_friday
from ffdo.recorder.store import RecordingStore

# (league_key, page) pairs in; for each, the page's body or the exception it caused.
Advise = Callable[[list[tuple[str, str]]], dict[tuple[str, str], Any]]

_FRESH = timedelta(hours=1)
_FRESH_NEAR_KICKOFF = timedelta(minutes=5)
_STATE_OVERDUE = timedelta(hours=24)
_PROJECTION_SOURCES = ("sleeper", "espn")
_APP = "app"

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Job:
    """One recording to make. For an "app" job, `kind` is also the page to ask for."""
    kind: str
    slot: Slot
    source: str
    league_key: str


def describe(exc: BaseException) -> str:
    """The exception's type and HTTP status only: its text can hold URLs and identities."""
    # The retry helper wraps the last response's error in a RuntimeError.
    for error in (exc, exc.__cause__):
        status = getattr(getattr(error, "response", None), "status_code", None)
        if status is not None:
            return f"{type(exc).__name__} {status}"
    return type(exc).__name__


def is_recent(at: datetime | None, now: datetime, wait: timedelta) -> bool:
    """Whether `at` is less than `wait` ago.

    A time still to come is not: the clock was wrong when it was noted, as it can
    be when the device has just started.
    """
    return at is not None and timedelta(0) <= now - at < wait


def quietly(change: Callable[..., None], *args: Any, **kwargs: Any) -> None:
    """Update the list of problems. Failing to must not cost a recording."""
    try:
        change(*args, **kwargs)
    except sqlite3.Error as exc:
        _log.warning("Could not update the problem %s: %s", args[:4], describe(exc))


# -- what is due ------------------------------------------------------------

def _cached(store: RecordingStore, key: str, fetch: Callable[[], Any], now: datetime,
            fresh: timedelta = _FRESH) -> tuple[Any, datetime | None, str | None]:
    """`fetch()`, or the saved copy while it is fresh or when fetching fails.

    Also returns when the value was fetched, and why fetching failed if it did.
    The value and its time are None when there has never been a copy.
    """
    value, at = store.cache_get(key) or (None, None)
    if is_recent(at, now, fresh):
        return value, at, None
    try:
        value = fetch()
    except Exception as exc:
        error = describe(exc)
        _log.warning("Could not refresh %s: %s", key, error)
        return value, at, error
    try:
        store.cache_put(key, value, at=now)
    except sqlite3.Error as exc:
        _log.warning("Could not save %s: %s", key, describe(exc))
    return value, now, None


def _state(store: RecordingStore, now: datetime) -> dict:
    """The NFL state, however old: the calendar in it holds for a whole season."""
    state, at, error = _cached(store, "nfl_state", sources.nfl_state, now)
    problem = ("nfl_state", "nfl_state", "sleeper", "")
    if error is None and at == now:
        quietly(store.clear_problem, *problem)
    elif error is not None and (
            at is None or not timedelta(0) <= now - at <= _STATE_OVERDUE):
        quietly(store.note, *problem, "failed", error, at=now)
    return state or {}


def _kickoffs(store: RecordingStore, state: dict, week: int, now: datetime) -> list[datetime]:
    season = state["season"]
    key = f"kickoffs:{season}:{week}"
    known, _ = store.cache_get(key) or ([], None)
    away = [datetime.fromisoformat(time) - now for time in known]
    if not known:
        fresh = timedelta(0)
    elif any(timedelta(minutes=-60) <= wait <= timedelta(minutes=65) for wait in away):
        # A game can move just before its window. Afterwards, an old copy would
        # report a miss at a time the game was no longer due.
        fresh = _FRESH_NEAR_KICKOFF
    else:
        fresh = _FRESH

    def fetch() -> list[str]:
        # An empty answer must not replace times that are already known.
        return [time.isoformat() for time in sources.kickoffs(season, week)] or known

    times, _, error = _cached(store, key, fetch, now, fresh)
    problem = ("kickoffs", f"kickoffs:{season}:w{week:02d}", "espn", "")
    if times or (error is None and now < week_friday(now, state, week)):
        quietly(store.clear_problem, *problem)
    elif week == current_week(now, state):
        quietly(store.note, *problem, "failed", error or "no kickoff times yet", at=now)
    return [datetime.fromisoformat(time) for time in times or []]


def _slot_jobs(slot: Slot, leagues: Sequence[TrackedLeague]) -> list[Job]:
    # draft_status is not checked: the stored one can be out of date.
    active = [league for league in leagues if not league.is_mock
              and league.season == slot.season and league.roster_id is not None]
    if slot.kind == "season":
        return [Job("season_projections", slot, source, "") for source in _PROJECTION_SOURCES]
    if slot.kind == "weekly":
        return ([Job("weekly_projections", slot, source, "") for source in _PROJECTION_SOURCES]
                + [Job("lineup", slot, _APP, league.league_key) for league in active])
    return ([Job("waivers", slot, _APP, league.league_key) for league in active]
            + [Job("claims", slot, "sleeper", league.league_key) for league in active
               if league.provider == "sleeper"])


def _retry_after(slot: Slot) -> timedelta:
    is_short = slot.closes - slot.opens <= timedelta(hours=1)
    return timedelta(minutes=5 if is_short else 30)


def check(store: RecordingStore, leagues: Sequence[TrackedLeague], now: datetime) -> list[Job]:
    """The jobs to run now. Also notes as "missed" what can no longer be recorded."""
    state = _state(store, now)
    week = current_week(now, state)
    weeks = [] if week is None else range(max(1, week - 1), week + 1)
    kickoffs = {number: _kickoffs(store, state, number, now) for number in weeks}

    started_at = store.started_at
    tracked_at = {league.league_key: datetime.fromisoformat(league.tracked_at)
                  for league in leagues}
    saved = {(r.kind, r.slot, r.source, r.league_key) for r in store.index()}
    problems = {(p.kind, p.slot, p.source, p.league_key): p for p in store.problems()}

    due = []
    for slot in slots(now, state, kickoffs):
        if now < slot.opens:
            continue
        for job in _slot_jobs(slot, leagues):
            key = (job.kind, slot.name, job.source, job.league_key)
            if key in saved:
                continue
            problem = problems.get(key)
            noted_at = None if problem is None else datetime.fromisoformat(problem.updated_at)
            if now < slot.closes:
                if not is_recent(noted_at, now, _retry_after(slot)):
                    due.append(job)
            elif (slot.opens >= max(started_at, tracked_at.get(job.league_key, started_at))
                  and (problem is None or problem.status != "missed")):
                quietly(store.note, *key, "missed", "window closed", at=now)
    return due


# -- recording --------------------------------------------------------------

def _fetch(job: Job, leagues: dict[str, TrackedLeague]) -> Any:
    season, week = job.slot.season, job.slot.week
    if job.kind == "season_projections":
        return (sources.sleeper_season if job.source == "sleeper" else sources.espn_season)(season)
    if job.kind == "weekly_projections":
        fetch = sources.sleeper_week if job.source == "sleeper" else sources.espn_week
        return fetch(season, week)
    return sources.claims(leagues[job.league_key].provider_league_id,
                          list(range(max(1, week - 1), week + 1)))


def _record(store: RecordingStore, job: Job, fetch: Callable[[], Any],
            now: Callable[[], datetime]) -> bool:
    """Save what `fetch` returns, unless the slot closed before it did."""
    key = (job.kind, job.slot.name, job.source)
    if now() >= job.slot.closes:
        return False
    try:
        payload = fetch()
        captured_at = now()
        if captured_at >= job.slot.closes:
            return False
        return store.save(*key, payload, season=job.slot.season, week=job.slot.week,
                          league_key=job.league_key, captured_at=captured_at)
    except Exception as exc:
        quietly(store.note, *key, job.league_key, "failed", describe(exc), at=now())
        return False


def run(store: RecordingStore, leagues: Sequence[TrackedLeague], jobs: Sequence[Job], *,
        advise: Advise, now: Callable[[], datetime]) -> int:
    """Do `jobs`, projections before advice. Returns how many recordings were saved."""
    by_key = {league.league_key: league for league in leagues}
    saved = sum(_record(store, job, lambda: _fetch(job, by_key), now)
                for job in jobs if job.source != _APP)

    advice = [job for job in jobs if job.source == _APP and now() < job.slot.closes]
    if not advice:
        return saved
    # Two kickoff windows can be open at once and want the same page.
    requests = list(dict.fromkeys((job.league_key, job.kind) for job in advice))
    try:
        pages = advise(requests)
    except Exception as exc:
        pages = dict.fromkeys(requests, exc)

    def page(job: Job) -> Any:
        body = pages[job.league_key, job.kind]
        if isinstance(body, Exception):
            raise body
        return body

    return saved + sum(_record(store, job, lambda: page(job), now) for job in advice)


def snapshot_for_draft(store: RecordingStore, league: TrackedLeague, now: datetime) -> int:
    """Save both sources for a draft happening now, once per recording day."""
    day = recording_day(now)
    slot = Slot("season", f"draft:{league.draft_id}:{day}", now, now + timedelta(days=1),
                league.season, None)
    jobs = [Job("season_projections", slot, source, "") for source in _PROJECTION_SOURCES
            if not store.has("season_projections", slot.name, source)]
    return sum(_record(store, job, lambda: _fetch(job, {}), lambda: now) for job in jobs)
