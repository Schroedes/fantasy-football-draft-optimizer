"""Records drafts: the board's advice, the final picks and an auction's high bids.

The boards and bids are only there while a draft is on, but the final picks stay
available, so they are fetched afterwards, even for a league the user has removed.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ffdo.domain.models import ProviderCredential, TrackedLeague
from ffdo.ingest.draft import _as_int
from ffdo.ingest.espn.client import BASE, EspnClient
from ffdo.recorder import sources
from ffdo.recorder.runner import describe, is_recent, quietly
from ffdo.recorder.schedule import recording_day
from ffdo.recorder.store import Recording, RecordingStore

_BOARD = "draft_board"
_PICKS = "draft_picks"
_LIVE_FOR = timedelta(hours=24)  # after its latest board, a draft may still be going on
_RETRY_AFTER = timedelta(minutes=30)
_CHECK_EVERY = timedelta(hours=6)
_GIVE_UP_AFTER = timedelta(days=120)
_WARN_EVERY = 60.0  # seconds
_POLL_IDLE = 10.0  # seconds, while an auction is not on

_log = logging.getLogger(__name__)


class MissingCredentialError(RuntimeError):
    """An ESPN draft can't be read without the user's ESPN login."""


# -- boards -----------------------------------------------------------------

def is_complete(body: dict) -> bool:
    return body.get("draft_status") == "complete"


def save_board(store: RecordingStore, league: TrackedLeague, body: dict, now: datetime) -> bool:
    """Save the first board shown at each number of picks made, on each recording day.

    The day counts because ESPN's number stays 0 for the whole draft: a look at the
    board weeks before would otherwise be the only one kept.
    """
    if "format" not in body or is_complete(body):
        return False
    key = (_BOARD, f"{league.draft_id}:{recording_day(now)}:{body['picks_made']}", "app")
    if store.has(*key, league.league_key):
        return False  # most requests end here, before the costly work of saving
    # The rosters and history name teams, and the final picks hold the same facts.
    payload = {key: value for key, value in body.items() if key not in ("rosters", "history")}
    payload["players"] = [player for player in body["players"] if not player["drafted"]]
    payload["your_roster_id"] = next(
        (roster["roster_id"] for roster in body.get("rosters") or [] if roster.get("is_you")), None)
    return store.save(*key, payload, season=league.season, league_key=league.league_key,
                      captured_at=now)


def _draft_id(board_slot: str) -> str:
    return board_slot.rsplit(":", 2)[0]


# -- final picks ------------------------------------------------------------

def _source(league_key: str) -> str:
    """Mock drafts have a provider of their own but come from Sleeper."""
    return "espn" if league_key.startswith("espn:") else "sleeper"


def _sleeper_result(draft_id: str) -> dict | None:
    """The finished draft, or None while it is still going."""
    draft = sources.draft(draft_id)
    if draft.get("status") != "complete":
        return None
    kept = ("type", "status", "season", "start_time", "last_picked", "settings",
            "slot_to_roster_id")
    return {
        "draft": {key: draft.get(key) for key in kept}
        | {"scoring_type": (draft.get("metadata") or {}).get("scoring_type")},
        "picks": [
            {key: pick.get(key) for key in
             ("pick_no", "round", "draft_slot", "roster_id", "player_id", "is_keeper")}
            | {"amount": _as_int((pick.get("metadata") or {}).get("amount"))}
            for pick in sources.draft_picks(draft_id)
        ],
    }


def _espn_result(league_key: str, credential: ProviderCredential | None) -> dict | None:
    """The finished draft, or None while it is still going."""
    if credential is None or not (credential.espn_s2 and credential.swid):
        raise MissingCredentialError
    _, league_id, season = league_key.split(":")
    client = EspnClient(credential.espn_s2, credential.swid)
    try:
        raw = client.get_json(f"{BASE}/seasons/{season}/segments/0/leagues/{league_id}"
                              "?view=mSettings&view=mDraftDetail")
    finally:
        client.close()
    detail = raw["draftDetail"]
    if not detail.get("drafted"):
        return None
    return {"picks": [
        {"pick_no": pick.get("overallPickNumber"), "round": pick.get("roundId"),
         "roster_id": pick.get("teamId"), "espn_player_id": pick["playerId"],
         "amount": _as_int(pick.get("bidAmount")), "is_keeper": pick.get("keeper")}
        for pick in detail.get("picks") or []
        # -1 marks a pick nobody made. A team defense's ID is negative too.
        if pick.get("playerId") not in (None, -1)
    ]}


def finish_draft(store: RecordingStore, league_key: str, draft_id: str, season: int,
                 now: datetime, *,
                 espn_credential: Callable[[], ProviderCredential | None]) -> bool:
    """Save the final picks if the draft is over. A failure is noted, not raised."""
    source = _source(league_key)
    key = (_PICKS, draft_id, source, league_key)
    try:
        if store.has(*key):
            return False
        if source == "espn":
            result = _espn_result(league_key, espn_credential())
        else:
            result = _sleeper_result(draft_id)
        if result is None:
            quietly(store.clear_problem, *key)  # an earlier failure has passed
            return False
        if not result["picks"]:
            # Saving it would be final, and the picks may only be late.
            raise sources.EmptySourceError("a finished draft without picks")
        return store.save(_PICKS, draft_id, source, result, season=season,
                          league_key=league_key, captured_at=now)
    except Exception as exc:
        try:
            store.note(*key, "failed", describe(exc), at=now)
        except Exception as error:  # a file error is not always an sqlite3 one
            _log.warning("Could not note that draft %s failed: %s", draft_id, describe(error))
        return False


def _is_due(store: RecordingStore, key: tuple[str, str, str, str], is_live: bool,
            now: datetime) -> bool:
    """Whether enough time has passed since the last look at this draft."""
    problem = store.problem(*key)
    looks = [None if problem is None else datetime.fromisoformat(problem.updated_at)]
    if is_live:
        wait = _RETRY_AFTER
    else:
        wait = _CHECK_EVERY
        remembered = store.cache_get(f"draft_check:{key[1]}")
        looks.append(None if remembered is None else remembered[1])
    return not any(is_recent(look, now, wait) for look in looks)


def finish_drafts(store: RecordingStore, now: datetime, *,
                  espn_credential: Callable[[], ProviderCredential | None]) -> None:
    """Look for the final picks of every draft whose board was recorded.

    This goes by the recordings alone, because the user may have removed the league.
    A board can be opened weeks before its draft, so an old one is checked less
    often but for a long time.
    """
    try:
        rows, problems = store.index(), store.problems()
    except Exception as exc:
        _log.warning("Could not look for finished drafts: %s", describe(exc))
        return

    latest_board, saved = {}, set()
    for row in rows:  # newest first
        if row.kind == _BOARD:
            latest_board.setdefault((row.league_key, _draft_id(row.slot)),
                                    datetime.fromisoformat(row.captured_at))
        elif row.kind == _PICKS:
            saved.add((row.league_key, row.slot))
    given_up = {(p.league_key, p.slot): datetime.fromisoformat(p.updated_at)
                for p in problems if p.kind == _PICKS and p.status == "missed"}

    for (league_key, draft_id), seen in latest_board.items():
        missed_at = given_up.get((league_key, draft_id))
        if (league_key, draft_id) in saved or (
                missed_at is not None and seen < missed_at <= now):
            continue
        key = (_PICKS, draft_id, _source(league_key), league_key)
        is_live = now - seen < _LIVE_FOR
        try:
            if missed_at is not None:
                # There is a newer board, so the draft is on after all, or the clock
                # was ahead when it was given up.
                store.clear_problem(*key)
            if now - seen > _GIVE_UP_AFTER:
                store.note(*key, "missed", "no final picks within 120 days", at=now)
            elif _is_due(store, key, is_live, now):
                season = int(league_key.rpartition(":")[2])
                done = finish_draft(store, league_key, draft_id, season, now,
                                    espn_credential=espn_credential)
                if not (done or is_live):
                    store.cache_put(f"draft_check:{draft_id}", True, at=now)
        except Exception as exc:  # the other drafts still get their turn
            _log.warning("Could not check draft %s: %s", draft_id, describe(exc))


# -- auction bids -----------------------------------------------------------

def _slots(value: Any) -> list[int]:
    """Slot numbers from a list or a comma-separated string, without any odd entries."""
    entries = value if isinstance(value, list) else str(value or "").split(",")
    return [slot for slot in map(_as_int, entries) if slot is not None]


def _bid(metadata: dict) -> dict:
    """The bid in a draft's metadata, as `RecordingStore.add_bid` takes it."""
    player_id = metadata.get("nominated_player_id")
    return {
        "player_id": str(player_id) if player_id else None,
        "amount": _as_int(metadata.get("highest_offer")),
        "offering_slot": _as_int(metadata.get("offering_slot")),
        "nominating_slot": _as_int(metadata.get("nominating_slot")),
        "passed_slots": _slots(metadata.get("passed_slots")),
    }


@dataclass(frozen=True, slots=True)
class Auction:
    """How much of one auction's bidding was saved."""
    draft_id: str
    league_key: str  # "" when none of its boards were saved
    bids: int
    last_bid: str | None


def auctions(store: RecordingStore) -> list[Auction]:
    """The auctions with saved bids, and those that should have some but have none."""
    counts = store.bid_counts()
    boards: dict[str, list[Recording]] = {}
    for row in store.index():  # newest first
        if row.kind == _BOARD and _source(row.league_key) == "sleeper":
            boards.setdefault(_draft_id(row.slot), []).append(row)
    found = [Auction(draft_id, boards[draft_id][0].league_key if draft_id in boards else "",
                     count, last) for draft_id, (count, last) in counts.items()]
    return found + [Auction(draft_id, rows[0].league_key, 0, None)
                    for draft_id, rows in boards.items()
                    if draft_id not in counts and _was_shown_live(store, rows)]


def _was_shown_live(store: RecordingStore, boards: list[Recording]) -> bool:
    """Whether these boards of one draft, newest first, show an auction going on."""
    for board in boards:
        for row in store.load(_BOARD, slot=board.slot, league_key=board.league_key):
            if row.payload.get("format") != "auction":
                return False
            if row.payload.get("draft_status") == "drafting":
                return True
    return False


class BidWatcher:
    """Follows one Sleeper auction while someone has its board open.

    `on_poll` gets each poll's error, or None once it went well. After a bid that
    could not be stored, only storing another one counts as going well.
    """

    def __init__(self, store: RecordingStore, draft_id: str, *, interval: float = 1.0,
                 idle_seconds: float = 120.0,
                 clock: Callable[[], float] = time.monotonic,
                 on_poll: Callable[[Exception | None], None] = lambda error: None) -> None:
        self._store = store
        self._draft_id = draft_id
        self._interval = interval
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._on_poll = on_poll
        self._is_on = False
        self._lost_a_bid = False
        self._touched = clock()
        self._last: dict | None = None
        self._warned: float | None = None

    def touch(self) -> None:
        """The board was polled again, so keep watching."""
        self._touched = self._clock()

    def poll_once(self) -> bool:
        """Record the high bid if it changed.

        False when the draft is complete or the board has gone quiet. A failure
        is neither: the next poll tries again.
        """
        if self._clock() - self._touched >= self._idle_seconds:
            return False
        try:
            draft = sources.draft(self._draft_id)
            self._is_on = draft.get("status") == "drafting"
            self._record(_bid(draft.get("metadata") or {}))
        except Exception as exc:
            self._warn(exc)
            self._on_poll(exc)
            return True
        if not self._lost_a_bid:
            self._on_poll(None)
        return draft.get("status") != "complete"

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set() and self.poll_once():
            stop.wait(self._interval if self._is_on else _POLL_IDLE)

    def _record(self, bid: dict) -> None:
        if self._last is None:
            # A watch that is resumed must not store the standing bid twice.
            stored = self._store.bids(self._draft_id)
            self._last = {key: stored[-1][key] for key in bid} if stored else {}
        # Without a nominated player there is no bid to store or to remember.
        if bid["player_id"] is None or bid == self._last:
            return
        self._lost_a_bid = True
        self._store.add_bid(self._draft_id, **bid, seen_at=datetime.now(timezone.utc))
        self._lost_a_bid = False
        self._last = bid

    def _warn(self, exc: Exception) -> None:
        """Log a failure, at most once a minute however long it lasts."""
        now = self._clock()
        if self._warned is None or now - self._warned >= _WARN_EVERY:
            self._warned = now
            _log.warning("Could not follow the bids of draft %s: %s",
                         self._draft_id, describe(exc))
