"""Pushes late-scratch alerts to the phone through Home Assistant.

Runs only where Home Assistant started the app, which is where the token it
needs exists. Every few minutes on a game day it looks at each league's lineup,
and it pushes each ruled-out starter once, or a few times if sending seems to fail.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from ffdo.domain.models import TrackedLeague

_API = "http://supervisor/core/api/services"
_OPTIONS = Path("/data/options.json")
_CHECK_EVERY = 300.0  # seconds
# A notification can arrive although sending it seemed to fail, so trying again
# until it works could repeat it all day.
_MAX_TRIES = 3
_PHONE = "mobile_app_"
_REASON = {
    "Out": "is out", "IR": "is on injured reserve", "PUP": "is on the PUP list",
    "Sus": "is suspended", "NA": "is away from the team",
    "Unprojected": "has no projection today and may not play",
}

_log = logging.getLogger(__name__)


class HomeAssistant:
    """Home Assistant's API, as an app reaches it through the Supervisor."""

    def __init__(self, token: str, *, service: str | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self._token = token
        self._service = (service or "").strip().removeprefix("notify.") or None
        self._transport = transport

    def _request(self, method: str, path: str = "", body: dict | None = None) -> httpx.Response:
        with httpx.Client(timeout=20, transport=self._transport, trust_env=False,
                          headers={"Authorization": f"Bearer {self._token}"}) as client:
            response = client.request(method, f"{_API}{path}", json=body)
            response.raise_for_status()
            return response

    def phones(self) -> list[str]:
        """The chosen notify action, or else one for each phone with the
        Home Assistant app."""
        if self._service:
            return [self._service]
        return sorted(
            name for domain in self._request("GET").json() if domain["domain"] == "notify"
            for name in domain["services"] if name.startswith(_PHONE))

    def notify(self, phone: str, title: str, message: str, *, tag: str,
               url: str | None = None) -> None:
        """A notification with the same `tag` replaces the earlier one."""
        # `ttl` and `priority` make Android deliver at once while it is idle, and
        # `interruption-level` gets past an iPhone's Focus. `clickAction` is
        # Android's name for `url`.
        data = {"tag": tag, "ttl": 0, "priority": "high",
                "push": {"interruption-level": "time-sensitive"}}
        if url:
            data |= {"url": url, "clickAction": url}
        self._request("POST", f"/notify/{phone}",
                      {"title": title, "message": message, "data": data})

    def show(self, title: str, message: str) -> None:
        """Put a message in Home Assistant's own notification list."""
        self._request("POST", "/persistent_notification/create",
                      {"title": title, "message": message,
                       "notification_id": "ffdo_scratch_alerts"})


def _reason(scratch: dict) -> str:
    return _REASON.get(scratch["status"], f"is ruled out ({scratch['status']})")


def _advice(scratch: dict) -> str:
    # The same words as web/scratches/scratches.js.
    new = scratch["replacement"]
    if new is None:
        return f"Nobody on your bench can fill {scratch['slot_label']}."
    start = f"Start {new['name']} ({new['team'] or 'no team'}, {new['points']:.1f} pts projected)"
    if not scratch["moves"]:
        return f"{start} at {scratch['slot_label']}."
    moves = ", ".join(f"{move['name']} to {move['to_slot']}" for move in scratch["moves"])
    return f"{start} and move {moves}."


def _notification(league: TrackedLeague, scratches: list[dict]) -> tuple[str, str]:
    if len(scratches) == 1:
        only = scratches[0]
        return f"{league.name}: {only['name']} {_reason(only)}", _advice(only)
    state = ("may not play" if any(s["status"] == "Unprojected" for s in scratches)
             else "are ruled out")
    return (f"{league.name}: {len(scratches)} starters {state}",
            "\n".join(f"{s['name']} {_reason(s)}. {_advice(s)}" for s in scratches))


def _team_page(league: TrackedLeague) -> str:
    """Where the lineup is set, which this app can't do itself."""
    if league.provider == "espn":
        return (f"https://fantasy.espn.com/football/team?leagueId={league.provider_league_id}"
                f"&teamId={league.roster_id}&seasonId={league.season}")
    return f"https://sleeper.com/leagues/{league.provider_league_id}"


def game_day(now: datetime) -> date:
    """The US date whose games are on. It turns at 12:00 UTC, early morning in
    the east, so a night game stays in its day and nobody is woken up."""
    return (now - timedelta(hours=12)).date()


class ScratchPush:
    """`leagues` lists the tracked leagues, `week` gives the season, week and
    schedule, and `scratches` a league's ruled-out starters."""

    def __init__(self, leagues: Callable[[], list[TrackedLeague]],
                 week: Callable[[], tuple[int, int, list[dict]]],
                 scratches: Callable[[TrackedLeague], list[dict]],
                 home: HomeAssistant, path: Path) -> None:
        self._leagues = leagues
        self._week = week
        self._scratches = scratches
        self._home = home
        self._path = path
        self._stop = threading.Event()
        # Notification key -> times tried. Also saved, but the disk can be full.
        self._tries: dict[str, int] = {}

    def start(self) -> None:
        # A daemon, so a check that is under way can't hold up a shutdown.
        threading.Thread(target=self._loop, name="scratch-push", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check(datetime.now(timezone.utc))
            except Exception as exc:
                _log.warning("Could not check for late scratches: %s", exc)
            self._stop.wait(_CHECK_EVERY)

    def check(self, now: datetime) -> None:
        """Push every ruled-out starter who plays today and wasn't pushed yet."""
        phone = self._phone()
        if phone is None:
            return
        season, week, games = self._week()
        today = game_day(now).isoformat()
        playing = {team for game in games
                   if game.get("date") == today and game.get("status") == "pre_game"
                   for team in (game.get("home"), game.get("away"))}
        if not playing:
            return
        for league in self._leagues():
            if (league.is_mock or league.season != season or league.roster_id is None
                    or league.draft_status != "complete"):
                continue
            try:
                scratches = self._scratches(league)
            except Exception as exc:
                _log.warning("Could not check %s for late scratches: %s",
                             league.league_key, type(exc).__name__)
                continue
            due = {self._key(league, week, s): s for s in scratches if s["team"] in playing}
            due = {key: s for key, s in due.items() if self._may_send(key)}
            if due:
                title, message = _notification(league, list(due.values()))
                self._send(list(due), lambda: self._home.notify(
                    phone, title, message, tag=next(iter(due)), url=_team_page(league)))

    def _phone(self) -> str | None:
        """Where to push. Says so once on the phone itself, or, if there is more
        than one to choose from, asks inside Home Assistant."""
        phones = self._home.phones()
        key = f"setup:{','.join(phones)}"
        if len(phones) == 1:
            if self._may_send(key):
                self._send([key], lambda: self._home.notify(
                    phones[0], "Late-scratch alerts are on",
                    "You'll hear here when a starter is ruled out on game day.", tag="setup"))
            return phones[0]
        if self._may_send(key):
            if phones:
                message = (
                    "Several phones have the Home Assistant app. Choose one under Settings > "
                    "Apps > Fantasy Football Draft Optimizer > Configuration, as the phone to "
                    f"notify: {', '.join(phones)}.")
            else:
                message = ("No phone has the Home Assistant app with notifications allowed, so "
                           "late-scratch alerts only show in the draft optimizer itself.")
            self._send([key], lambda: self._home.show(
                "Late-scratch alerts need a phone", message))
        return None

    def _send(self, keys: list[str], send: Callable[[], None]) -> None:
        """Send one notification, about everything in `keys`. The try is counted
        first, so that a crash or a lost answer can't lead to one try too many."""
        for key in keys:
            self._count(key, self._tried(key) + 1)
        try:
            send()
        except httpx.HTTPError as exc:
            _log.warning("Could not send a late-scratch notification: %s", type(exc).__name__)
            return
        for key in keys:
            self._count(key, _MAX_TRIES)   # done, so no more tries

    # -- what was sent already, kept across restarts

    @staticmethod
    def _key(league: TrackedLeague, week: int, scratch: dict) -> str:
        return f"{league.league_key}:{week}:{scratch['player_id']}"

    def _connect(self) -> closing[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._path)
        conn.execute("CREATE TABLE IF NOT EXISTS scratch_push "
                     "(key TEXT PRIMARY KEY, tries INTEGER NOT NULL)")
        return closing(conn)

    def _may_send(self, key: str) -> bool:
        return self._tried(key) < _MAX_TRIES

    def _tried(self, key: str) -> int:
        saved = 0
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT tries FROM scratch_push WHERE key = ?", (key,)).fetchone()
                saved = row[0] if row else 0
        except (OSError, sqlite3.Error) as exc:
            _log.warning("Could not read which alerts were sent: %s", type(exc).__name__)
        return max(saved, self._tries.get(key, 0))

    def _count(self, key: str, tries: int) -> None:
        self._tries[key] = tries
        try:
            with self._connect() as conn, conn:
                conn.execute("INSERT OR REPLACE INTO scratch_push VALUES (?, ?)", (key, tries))
        except (OSError, sqlite3.Error) as exc:
            _log.warning("Could not save that an alert was sent: %s", type(exc).__name__)


def from_environment(leagues, week, scratches, path: Path) -> ScratchPush | None:
    """A `ScratchPush` if Home Assistant runs this app, or else None."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    try:
        service = json.loads(_OPTIONS.read_text()).get("notify_service")
    except (OSError, ValueError, AttributeError):
        service = None
    return ScratchPush(leagues, week, scratches, HomeAssistant(token, service=service), path)
