"""Hooks the recorder into the running app, and serves its page and download.

The app must behave as if the recorder were not there. So pages go out before
they are looked at, the work happens on threads of its own, and a failure is
logged and goes no further. This module must not import the app, which imports it.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ffdo.api.store import LeagueStore
from ffdo.domain.models import ProviderCredential, TrackedLeague
from ffdo.recorder.drafts import (
    _WARN_EVERY,
    BidWatcher,
    finish_draft,
    finish_drafts,
    is_complete,
    save_board,
)
from ffdo.recorder.export import build_export
from ffdo.recorder.runner import _describe, check
from ffdo.recorder.schedule import recording_day
from ffdo.recorder.scrub import scrub
from ffdo.recorder.store import RECORDINGS_PATH, Problem, Recording, RecordingStore

if TYPE_CHECKING:
    from fastapi import FastAPI

_PAGE = re.compile(r"/api/leagues/([^/]+)/(board|board/live|lineup|waivers)")
_MAX_BODY = 5_000_000  # bytes
_QUEUE_SIZE = 100
_MAX_QUEUED = 20_000_000  # bytes, all queued pages together
_CHILD_TIMEOUT = 900  # seconds
_STOP_WITHIN = 2.0  # seconds
_ASK_EVERY = timedelta(minutes=5)
_PROBLEMS_FOR = timedelta(days=14)
_SHOWN = 50

_log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def run_child(args: list[str]) -> None:
    """Run the recorder's command line in a process of its own and wait for it."""
    # Its output is dropped, because a traceback can quote what it was working with.
    try:
        code = subprocess.run(
            [sys.executable, "-m", "ffdo.recorder", *args], timeout=_CHILD_TIMEOUT,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode
    except subprocess.TimeoutExpired:
        _log.warning("The recorder's %s command was ended after %d minutes",
                     args[0], _CHILD_TIMEOUT // 60)
        return
    if code != 0:
        _log.warning("The recorder's %s command failed with exit code %d", args[0], code)


# -- recording --------------------------------------------------------------

class _PageQueue(queue.Queue):
    """A queue of pages that knows how many bytes they hold together."""

    size = 0

    # queue.Queue calls these two with its lock held.
    def _put(self, item: tuple | None) -> None:
        super()._put(item)
        self.size += len(item[2]) if item is not None else 0

    def _get(self) -> tuple | None:
        item = super()._get()
        self.size -= len(item[2]) if item is not None else 0
        return item


class Recorder:
    """Records while the app's server runs: on a schedule, and what the user is shown."""

    def __init__(self, leagues: Callable[[], LeagueStore], path: Path, *,
                 check_every: float, spawn: Callable[[list[str]], None]) -> None:
        self.running = False
        self._leagues = leagues
        self._path = path
        self._check_every = check_every
        self._spawn = spawn
        self._stop = threading.Event()
        self._queue = _PageQueue(_QUEUE_SIZE)
        self._threads: list[threading.Thread] = []
        self._warned: dict[str, float] = {}
        # Both by draft ID, and used by the worker thread alone.
        self._watchers: dict[str, tuple[BidWatcher, threading.Thread]] = {}
        self._snapshots: dict[str, tuple[datetime, threading.Thread]] = {}

    @cached_property
    def store(self) -> RecordingStore:
        return RecordingStore(self._path)

    def start(self) -> None:
        if self.running:
            return
        self._stop = threading.Event()
        self._queue = _PageQueue(_QUEUE_SIZE)
        self._threads = []
        self._thread("recorder-worker", self._work, self._stop, self._queue)
        self._thread("recorder-loop", self._loop, self._stop)
        self.running = True

    def stop(self) -> None:
        """End the threads, without waiting long for one that is busy.

        They are daemons, so one that is still busy ends with the process. A
        recording is saved in one transaction, so none is left half saved.
        """
        self.running = False
        self._stop.set()
        try:
            self._queue.put_nowait(None)  # wakes a worker that has nothing to do
        except queue.Full:
            pass
        deadline = time.monotonic() + _STOP_WITHIN
        for thread in list(self._threads):
            thread.join(max(0.0, deadline - time.monotonic()))

    def warn(self, message: str) -> None:
        """Log a warning, at most once a minute however often it comes up."""
        now = time.monotonic()
        last = self._warned.get(message)
        if last is None or now - last >= _WARN_EVERY:
            self._warned[message] = now
            _log.warning("%s", message)

    def attempt(self, what: str, step: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """What `step` returns, or None if it fails. The failure is logged by type only."""
        try:
            return step(*args, **kwargs)
        except Exception as exc:
            self.warn(f"Could not {what}: {_describe(exc)}")
            return None

    def _thread(self, name: str, target: Callable[..., None], *args: Any) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        thread.start()
        self._threads = [t for t in self._threads if t.is_alive()] + [thread]
        return thread

    # -- on a schedule

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.attempt("finish a recording pass", self.tick)
            stop.wait(self._check_every)

    def tick(self) -> None:
        """Do what is due now. Each step goes ahead even if another fails."""
        jobs = self.attempt("check what is due", lambda: check(
            self.store, self._leagues().list(), _now()))
        self.attempt("look for finished drafts", lambda: finish_drafts(
            self.store, _now(), espn_credential=self._espn_credential))
        # None means the check failed. The run checks again itself, so let it try
        # rather than miss something. After a stop, a run would outlive the app.
        if jobs != [] and not self._stop.is_set():
            self.attempt("start a recording run", self._spawn, ["run"])

    def league_names(self) -> dict[str, str]:
        """For the page only: names are never saved or exported."""
        return {league.league_key: league.name for league in self._leagues().list()}

    def _espn_credential(self) -> ProviderCredential | None:
        return self._leagues().get_credential("espn")

    # -- what the user is shown

    def observe(self, league_key: str, page: str, body: bytes) -> None:
        """Queue a page that was just shown. Never blocks or raises."""
        try:
            if self._queue.size + len(body) > _MAX_QUEUED:
                raise queue.Full
            self._queue.put_nowait((league_key, page, body, _now()))
        except queue.Full:
            self.warn(f"Too much to record, so a {page} page was dropped")

    def drain(self) -> None:
        """Wait until every queued page has been handled. For tests."""
        self._queue.join()

    def _work(self, stop: threading.Event, pages: _PageQueue) -> None:
        while not stop.is_set():
            item = pages.get()
            if item is not None:
                self.attempt(f"record a {item[1]} page", self._handle, *item)
            pages.task_done()

    def _handle(self, league_key: str, page: str, body: bytes, now: datetime) -> None:
        league = self._leagues().get(league_key)
        if league is None:
            return
        content = json.loads(body)
        if page in ("lineup", "waivers"):
            if not league.is_mock:
                self._save_seen(league, page, content, now)
            return
        self.attempt("watch the bids", self._watch_bids, league, content)
        if page != "board":
            return
        if is_complete(content):
            finish_draft(self.store, league_key, league.draft_id, league.season, now,
                         espn_credential=self._espn_credential)
        else:
            self.attempt("save the board", save_board, self.store, league, content, now)
            self.attempt("ask for a draft-day snapshot", self._ask_for_snapshot, league, now)

    def _save_seen(self, league: TrackedLeague, page: str, content: Any, now: datetime) -> None:
        kind = f"{page}_seen"
        latest = self.store.latest(kind, "app", league.league_key)
        if latest is None or latest.payload != scrub(content):
            self.store.save(kind, now.isoformat(timespec="microseconds"), "app", content,
                            season=league.season, league_key=league.league_key,
                            captured_at=now)

    def _watch_bids(self, league: TrackedLeague, content: dict) -> None:
        """Follow a Sleeper auction, with one watcher however many boards are open."""
        # The live page doesn't hold the status, but the app stores it on each request.
        if (league.provider not in ("sleeper", "sleeper-mock")
                or league.draft_status == "complete" or is_complete(content)):
            return
        watcher, thread = self._watchers.get(league.draft_id, (None, None))
        is_watched = thread is not None and thread.is_alive()
        # The stored type is from when the league was tracked, and drafts get switched.
        # The board tells the real one. The live page doesn't, so it only keeps a
        # watch going, and starts one going by the stored type.
        if "format" in content:
            is_auction = content["format"] == "auction"
        else:
            is_auction = is_watched or league.draft_type == "auction"
        if not is_auction:
            return
        if is_watched:
            watcher.touch()
            return
        watcher = BidWatcher(self.store, league.draft_id)
        thread = self._thread("recorder-bids", watcher.run, self._stop)
        self._watchers[league.draft_id] = watcher, thread

    def _ask_for_snapshot(self, league: TrackedLeague, now: datetime) -> None:
        """Have today's projections saved for this draft, if they are not yet."""
        asked_at, thread = self._snapshots.get(league.draft_id, (None, None))
        if thread is not None and (thread.is_alive() or now - asked_at < _ASK_EVERY):
            return
        slot = f"draft:{league.draft_id}:{recording_day(now)}"  # as snapshot_for_draft names it
        if all(self.store.has("season_projections", slot, source)
               for source in ("sleeper", "espn")):
            return
        thread = self._thread("recorder-snapshot", self.attempt, "start a draft-day snapshot",
                              self._spawn, ["draft", league.league_key])
        self._snapshots[league.draft_id] = now, thread


# -- the hook ---------------------------------------------------------------

def _copying(send: Send, recorder: Recorder, league_key: str, page: str) -> Send:
    """`send`, which also shows `recorder` the whole body of a 200 once it has gone out."""
    chunks: list[bytes] | None = None  # None while there is nothing to keep
    size = 0

    def keep(message: Message) -> None:
        nonlocal chunks, size
        if message["type"] == "http.response.start":
            chunks = [] if message["status"] == 200 else None
        elif message["type"] == "http.response.body" and chunks is not None:
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            if size > _MAX_BODY:
                chunks = None
                recorder.warn(f"A {page} page was too large to record")
            elif not message.get("more_body", False):
                recorder.observe(league_key, page, b"".join(chunks))

    async def forward(message: Message) -> None:
        await send(message)
        recorder.attempt("copy a page", keep, message)

    return forward


class _Middleware:
    """Starts and stops the recorder with the server, and shows it four of the pages."""

    def __init__(self, app: ASGIApp, recorder: Recorder) -> None:
        self._app = app
        self._recorder = recorder

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] == "http" and scope["method"] == "GET" and self._recorder.running:
            match = _PAGE.fullmatch(scope["path"])  # the server has already decoded it
            if match is not None:
                send = _copying(send, self._recorder, *match.groups())
        await self._app(scope, receive, send)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def forward(message: Message) -> None:
            await send(message)
            if message["type"] == "lifespan.startup.complete":
                self._recorder.attempt("start the recorder", self._recorder.start)

        try:
            await self._app(scope, receive, forward)
        finally:
            # Blocks the event loop, which has nothing left to serve.
            self._recorder.attempt("stop the recorder", self._recorder.stop)


def install(app: FastAPI, leagues: Callable[[], LeagueStore], *,
            path: Path = RECORDINGS_PATH, leagues_db: Path = Path("data") / "ffdo.db",
            check_every: float = 300.0,
            spawn: Callable[[list[str]], None] = run_child) -> Recorder:
    """Add the recorder to `app`. Nothing runs until a server starts the app."""
    installed = getattr(app.state, "recorder", None)
    if installed is not None:
        return installed  # a second one would record everything twice
    recorder = app.state.recorder = Recorder(leagues, path, check_every=check_every, spawn=spawn)

    # Plain functions, so that the server runs them off its event loop.
    def recordings_page(request: Request) -> HTMLResponse:
        return HTMLResponse(_page(recorder, path), headers={"Cache-Control": "no-store"})

    def export(request: Request) -> _ExportResponse:
        return _export(path, leagues_db)

    app.add_middleware(_Middleware, recorder=recorder)
    # First, because a static mount at "/" would hide any route added after it.
    app.router.routes[:0] = [Route("/recordings", recordings_page),
                             Route("/api/recordings/export", export)]
    return recorder


# -- the download -----------------------------------------------------------

class _ExportResponse(FileResponse):
    """Sends a file, then removes its folder, even if the client has left."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            shutil.rmtree(Path(self.path).parent, ignore_errors=True)


def _export(path: Path, leagues_db: Path) -> _ExportResponse:
    folder = Path(tempfile.mkdtemp(prefix="ffdo-export-"))
    try:
        name = f"ffdo-recordings-{_now():%Y-%m-%d}.zip"
        build_export(path, leagues_db, folder / name)
        return _ExportResponse(folder / name, media_type="application/zip", filename=name,
                               headers={"Cache-Control": "no-store"})
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


# -- the page ---------------------------------------------------------------

_KINDS = {
    "season_projections": "Season projections and draft rankings",
    "weekly_projections": "Weekly projections",
    "lineup": "Lineup advice",
    "waivers": "Waiver advice",
    "claims": "Waiver claims",
    "draft_board": "Draft advice",
    "draft_picks": "Final draft picks",
    "lineup_seen": "Lineup page you opened",
    "waivers_seen": "Waiver page you opened",
    "nfl_state": "NFL season calendar",
    "kickoffs": "Game times",
}
_SOURCES = {"sleeper": "Sleeper", "espn": "ESPN", "app": "This app"}
_PROVIDERS = {"sleeper": "Sleeper", "sleeper-mock": "Sleeper mock draft", "espn": "ESPN"}

_HTML = """\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Recordings</title>
<link rel="stylesheet" href="/app.css">
<style>
.discovered-list small {{ display: block; color: var(--muted); overflow-wrap: anywhere; }}
</style>
</head>
<body>
<div id="shell">
  <header id="switcher-bar"><a href="/" class="brand">FFDO</a></header>
  <main id="view">
    <div class="card">
      <h1>Recordings</h1>
      <p><a href="/api/recordings/export">Download</a></p>
      {body}
    </div>
  </main>
</div>
</body>
</html>
"""


def _time(stamp: str) -> str:
    return f"{datetime.fromisoformat(stamp):%Y-%m-%d %H:%M} UTC"


def _size(count: int) -> str:
    return f"{count / 1e6:.1f} MB" if count >= 1e6 else f"{count / 1e3:.0f} kB"


def _day(text: str) -> str:
    day = date.fromisoformat(text)
    return f"{day:%b} {day.day}"


def _occasion(kind: str, slot: str) -> str:
    """What a slot's name stands for, or the name itself if it can't be read."""
    if kind in ("nfl_state", "draft_picks"):
        return ""  # there is only one, and its name would mean nothing
    try:
        if kind.endswith("_seen"):
            datetime.fromisoformat(slot)
            return ""  # the time it was saved is shown anyway
        match slot.split(":", 3):
            case [_, picks] if kind == "draft_board":
                return f"after {int(picks)} pick{'' if int(picks) == 1 else 's'}"
            case ["season" | "evening", day]:
                return _day(day)
            case ["draft", _, day]:
                return f"Draft day, {_day(day)}"
            case ["kickoffs", _, week]:
                return f"Week {int(week[1:])}"
            case ["weekly", _, week, "fri"]:
                return f"Week {int(week[1:])}, Friday"
            case ["weekly", _, week, kickoff]:
                at = datetime.fromisoformat(kickoff)
                return f"Week {int(week[1:])}, before the {at:%b} {at.day} {at:%H:%M} UTC games"
    except ValueError:
        pass
    return slot


def _reason(problem: Problem) -> str:
    """Why something was not saved, from the few details the recorder notes."""
    name, detail = _SOURCES.get(problem.source, problem.source), problem.detail
    if problem.status == "missed":
        return "The time to save it passed"
    if detail == "MissingCredentialError":
        return "Connect ESPN again in the app"
    if status := re.fullmatch(r"\w+ (\d{3})", detail):
        return f"{name} answered with an error ({status[1]})"
    if re.fullmatch(r"\w*Timeout\w*", detail):
        return f"{name} did not answer in time"
    if detail == "RuntimeError" and problem.source != "app":
        # All that is left of a timeout or lost connection once the retries are used up.
        return f"{name} could not be reached"
    if detail in ("EmptySourceError", "no kickoff times yet"):
        return f"{name} had nothing to give yet"
    return f"Something went wrong ({detail})"


def _league(league_key: str, names: dict[str, str]) -> str:
    """The league's name, or what its key tells when the user has removed it."""
    if names.get(league_key):
        return names[league_key]
    match league_key.split(":"):
        case [provider, _, season]:
            return f"{_PROVIDERS.get(provider, provider)} {season}"
    return league_key


def _item(row: Recording | Problem, names: dict[str, str], *notes: str, badge: str = "") -> str:
    details = " · ".join(filter(None, (
        _SOURCES.get(row.source, row.source), _league(row.league_key, names),
        _occasion(row.kind, row.slot), *notes)))
    label = f' <span class="badge muted">{escape(badge)}</span>' if badge else ""
    return (f'<li><span class="lg-name">{escape(_KINDS.get(row.kind, row.kind))}</span>{label}'
            f"<small>{escape(details)}</small></li>")


def _section(title: str, intro: str, items: list[str]) -> str:
    if not items:
        return ""
    return f'<h2>{title}</h2>{intro}<ul class="discovered-list">{"".join(items)}</ul>'


def _contents(recorder: Recorder, path: Path) -> str:
    try:
        # Reading would create the file, and looking at the page must not.
        if not path.exists():
            return "<p>Nothing recorded yet.</p>"
        saved = recorder.store.index(_SHOWN)
        problems = recorder.store.problems()
        size = _size(path.stat().st_size)
    except Exception as exc:
        recorder.warn(f"Could not read the recordings: {_describe(exc)}")
        return "<p>The recordings can't be read right now. Try again in a minute.</p>"

    names = recorder.attempt("look up the league names", recorder.league_names) or {}
    since = _now() - _PROBLEMS_FOR
    recent = [p for p in problems if datetime.fromisoformat(p.updated_at) >= since]
    summary = (f"Last saved {_time(saved[0].captured_at)}. File size: {size}." if saved
               else "Nothing recorded yet.")
    return f"<p>{summary}</p>" + _section(
        "Not saved in the last 14 days",
        "<p>Missed: the time to save it has passed, so it stays missing.<br>"
        "Failed: the last try did not work. It is tried again while there is still time.</p>",
        [_item(p, names, _reason(p), _time(p.updated_at), badge=p.status.capitalize())
         for p in recent],
    ) + _section(f"Latest {_SHOWN} saved", "",
                 [_item(r, names, _time(r.captured_at)) for r in saved])


def _page(recorder: Recorder, path: Path) -> str:
    status = ("The recorder is running." if recorder.running else
              "The recorder is not running, so nothing new is being saved.")
    return _HTML.format(body=f"<p>{status}</p>{_contents(recorder, path)}")
