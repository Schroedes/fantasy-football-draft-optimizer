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
from datetime import datetime, timedelta, timezone
from functools import cached_property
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
from ffdo.recorder.page import Failure, explain, render
from ffdo.recorder.runner import Job, check, describe, is_recent
from ffdo.recorder.schedule import recording_day
from ffdo.recorder.settings import save_league_settings
from ffdo.recorder.store import RECORDINGS_PATH, RecordingStore

if TYPE_CHECKING:
    from fastapi import FastAPI

_PAGE = re.compile(r"/api/leagues/([^/]+)/(board|board/live|lineup|waivers)")
_MAX_BODY = 5_000_000  # bytes
_QUEUE_SIZE = 100
_MAX_QUEUED = 20_000_000  # bytes, all queued pages together
_CHILD_TIMEOUT = 900  # seconds
_STOP_WITHIN = 2.0  # seconds
_ASK_EVERY = timedelta(minutes=5)
_RUN_AGAIN_AFTER = timedelta(minutes=30)
_DRAFT_IS_ON_FOR = timedelta(minutes=10)  # after a board was last seen
_URGENT = timedelta(hours=1)

_log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def run_child(args: list[str]) -> bool:
    """Run the recorder's command line in a process of its own. Returns whether it succeeded."""
    # Its output is dropped, because a traceback can quote what it was working with.
    try:
        code = subprocess.run(
            [sys.executable, "-m", "ffdo.recorder", *args], timeout=_CHILD_TIMEOUT,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode
    except subprocess.TimeoutExpired:
        _log.warning("The recorder's %s command was ended after %d minutes",
                     args[0], _CHILD_TIMEOUT // 60)
        return False
    if code != 0:
        _log.warning("The recorder's %s command failed with exit code %d", args[0], code)
    return code == 0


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
                 check_every: float, spawn: Callable[[list[str]], bool]) -> None:
        self.running = False
        # What went wrong, for the page. In memory, because the disk may be the reason.
        self.failures: dict[tuple[str, ...], Failure] = {}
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
        self._board_seen: datetime | None = None  # set by the worker, read by the loop
        self._run_failed: datetime | None = None  # used by the loop alone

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

    def failed(self, reason: str, step: str, league_key: str = "", page: str = "") -> None:
        """Show a failure on the recorder's page, until `succeeded` is called for the same."""
        self.failures[step, league_key, page] = Failure(step, league_key, page, reason, _now())

    def succeeded(self, step: str, league_key: str = "", page: str = "") -> None:
        self.failures.pop((step, league_key, page), None)

    def attempt(self, what: str, step: Callable[..., Any], *args: Any,
                about: tuple[str, ...] = ()) -> Any:
        """What `step` returns, or None if it fails. The failure is logged by type only.

        With `about`, the arguments for `failed`, it shows on the recorder's page too.
        """
        try:
            return step(*args)
        except Exception as exc:
            self.warn(f"Could not {what}: {describe(exc)}")
            if about:
                self.failed(explain(exc), *about)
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
        """Do what is due now. Each step goes ahead even if another fails.

        The run comes first, because it can have the least time left.
        """
        jobs = self.attempt("check what is due", lambda: check(
            self.store, self._leagues().list(), _now()), about=("check",))
        if jobs is not None:
            self.succeeded("check")
        # None means the check failed. The run checks again itself, so let it try
        # rather than miss something. After a stop, a run would outlive the app.
        if jobs != [] and not self._stop.is_set() and self._may_run(jobs or [], _now()):
            done = self._command("start a recording run", ["run"], "run")
            self._run_failed = None if done else _now()
        if self._stop.is_set():
            return
        self.attempt("save the league settings", self._save_settings, about=("settings",))
        self.attempt("look for finished drafts", lambda: finish_drafts(
            self.store, _now(), espn_credential=self._espn_credential))

    def _may_run(self, jobs: list[Job], now: datetime) -> bool:
        """A run is heavy, so it stays out of a draft's way and is not repeated in vain."""
        return any(job.slot.closes - now <= _URGENT for job in jobs) or not (
            is_recent(self._board_seen, now, _DRAFT_IS_ON_FOR)
            or is_recent(self._run_failed, now, _RUN_AGAIN_AFTER))

    def _command(self, what: str, args: list[str], *about: str) -> bool:
        """Run the recorder's command line, which notes for itself what a source refused."""
        done = self.attempt(what, lambda: bool(self._spawn(args)), about=about)
        if done:
            self.succeeded(*about)
        elif done is False:  # None has been shown already
            self.failed("It stopped early or took too long", *about)
        return bool(done)

    def _save_settings(self) -> None:
        save_league_settings(self.store, self._leagues().list(), _now())
        self.succeeded("settings")

    def league_names(self) -> dict[str, str]:
        """For the page only: names are never saved or exported."""
        return {league.league_key: league.name for league in self._leagues().list()}

    def _espn_credential(self) -> ProviderCredential | None:
        return self._leagues().get_credential("espn")

    # -- what the user is shown

    def observe(self, league_key: str, page: str, body: bytes) -> None:
        """Queue a page that was just shown. Never blocks or raises."""
        about = "skip", league_key, page
        try:
            if self._queue.size + len(body) > _MAX_QUEUED:
                raise queue.Full
            self._queue.put_nowait((league_key, page, body, _now()))
            self.succeeded(*about)
        except queue.Full:
            self.warn(f"Too much to record, so a {page} page was dropped")
            self.failed("Too much was waiting to be saved, so this was skipped", *about)

    def drain(self) -> None:
        """Wait until every queued page has been handled. For tests."""
        self._queue.join()

    def _work(self, stop: threading.Event, pages: _PageQueue) -> None:
        while not stop.is_set():
            item = pages.get()
            if item is not None:
                league_key, page, _, _ = item
                about = "save", league_key, page
                if self.attempt(f"record a {page} page", self._handle, *item, about=about):
                    self.succeeded(*about)
            pages.task_done()

    def _handle(self, league_key: str, page: str, body: bytes, now: datetime) -> bool:
        """Record one page. True if that worked, not if there was nothing new to save."""
        league = self._leagues().get(league_key)
        if league is None:
            return False
        content = json.loads(body)
        if page in ("lineup", "waivers"):
            return not league.is_mock and self.store.save_change(
                f"{page}_seen", "app", content, season=league.season, league_key=league_key,
                at=now)
        # The live page doesn't hold the status, but the app stores it on each request.
        is_over = is_complete(content) or league.draft_status == "complete"
        if not is_over:
            self._board_seen = now
            self.attempt("watch the bids", self._watch_bids, league, content,
                         about=("bids", league_key))
        if page == "board/live":
            return True
        if is_complete(content):
            finish_draft(self.store, league_key, league.draft_id, league.season, now,
                         espn_credential=self._espn_credential)
            return False
        saved = self.attempt("save the board", save_board, self.store, league, content, now,
                             about=("save", league_key, page))
        self.attempt("ask for a draft-day snapshot", self._ask_for_snapshot, league, now)
        return bool(saved)

    def _watch_bids(self, league: TrackedLeague, content: dict) -> None:
        """Follow a Sleeper auction, with one watcher however many boards are open."""
        if league.provider not in ("sleeper", "sleeper-mock"):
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

        def on_poll(error: Exception | None) -> None:
            if error is None:
                self.succeeded("bids", league.league_key)
            else:
                self.failed(explain(error, "sleeper"), "bids", league.league_key)

        watcher = BidWatcher(self.store, league.draft_id, on_poll=on_poll)
        thread = self._thread("recorder-bids", watcher.run, self._stop)
        self._watchers[league.draft_id] = watcher, thread

    def _ask_for_snapshot(self, league: TrackedLeague, now: datetime) -> None:
        """Have today's projections saved for this draft, if they are not yet."""
        asked_at, thread = self._snapshots.get(league.draft_id, (None, None))
        if thread is not None and (thread.is_alive() or is_recent(asked_at, now, _ASK_EVERY)):
            return
        slot = f"draft:{league.draft_id}:{recording_day(now)}"  # as snapshot_for_draft names it
        if all(self.store.has("season_projections", slot, source)
               for source in ("sleeper", "espn")):
            return
        thread = self._thread("recorder-snapshot", self._command, "start a draft-day snapshot",
                              ["draft", league.league_key], "draft", league.league_key)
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
                recorder.failed("The page was too large to save", "skip", league_key, page)
            elif not message.get("more_body", False):
                recorder.observe(league_key, page, b"".join(chunks))

    async def forward(message: Message) -> None:
        await send(message)
        recorder.attempt("copy a page", keep, message, about=("skip", league_key, page))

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
            spawn: Callable[[list[str]], bool] = run_child) -> Recorder:
    """Add the recorder to `app`. Nothing runs until a server starts the app."""
    installed = getattr(app.state, "recorder", None)
    if installed is not None:
        return installed  # a second one would record everything twice
    recorder = app.state.recorder = Recorder(leagues, path, check_every=check_every, spawn=spawn)

    # Plain functions, so that the server runs them off its event loop.
    def recordings_page(request: Request) -> HTMLResponse:
        return HTMLResponse(render(recorder, path, _now()), headers={"Cache-Control": "no-store"})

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
