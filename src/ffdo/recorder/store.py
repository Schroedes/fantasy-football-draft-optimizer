"""The recordings file: one SQLite database for everything the recorder keeps.

Unlike the app's ledgers, write errors surface to the caller, so a snapshot
that was not saved is never treated as saved.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import zlib
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ffdo.recorder.scrub import scrub

RECORDINGS_PATH = Path("data") / "recordings.sqlite"

_log = logging.getLogger(__name__)

# Only these mean the file itself is bad. "Locked", "disk full" and the like
# must never cause a good file to be set aside.
_DAMAGED = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payloads (sha256 TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS recordings (
    kind TEXT NOT NULL, slot TEXT NOT NULL, source TEXT NOT NULL,
    league_key TEXT NOT NULL, season INTEGER, week INTEGER,
    captured_at TEXT NOT NULL, sha256 TEXT NOT NULL,
    UNIQUE (kind, slot, source, league_key)
);
CREATE TABLE IF NOT EXISTS problems (
    kind TEXT NOT NULL, slot TEXT NOT NULL, source TEXT NOT NULL,
    league_key TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, slot, source, league_key)
);
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bids (
    draft_id TEXT NOT NULL, player_id TEXT, amount INTEGER, offering_slot INTEGER,
    nominating_slot INTEGER, passed_slots TEXT NOT NULL, seen_at TEXT NOT NULL
);
"""

_KEY = "kind = ? AND slot = ? AND source = ? AND league_key = ?"


def _stamp(at: datetime | None) -> str:
    """UTC ISO text, so that sorting the text sorts by time."""
    return (at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def set_aside_files(path: Path) -> list[str]:
    """The names of the damaged files that were replaced by the one at `path`."""
    return sorted(file.name for file in path.parent.glob(f"{path.stem}.corrupt-*.sqlite"))


def _is_damage(exc: sqlite3.DatabaseError) -> bool:
    # The low byte is the primary result code. An error raised by a wrapper has none.
    return getattr(exc, "sqlite_errorcode", 0) & 0xFF in _DAMAGED


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


def _holds(data: bytes, raw: bytes) -> bool:
    """Whether a stored payload can still be read back as `raw`."""
    try:
        return zlib.decompress(data) == raw
    except zlib.error:
        return False


@dataclass(frozen=True, slots=True)
class Recording:
    kind: str
    slot: str
    source: str
    league_key: str
    season: int | None
    week: int | None
    captured_at: str
    payload: Any


@dataclass(frozen=True, slots=True)
class Problem:
    kind: str
    slot: str
    source: str
    league_key: str
    status: str
    detail: str
    updated_at: str


class RecordingStore:
    def __init__(self, path: Path = RECORDINGS_PATH, *, timeout: float = 30.0) -> None:
        self._path = path
        self._timeout = timeout

    # -- connection --------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=self._timeout)
        try:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            if conn.execute("SELECT 1 FROM meta WHERE key = 'started_at'").fetchone() is None:
                with conn:
                    conn.execute("INSERT OR IGNORE INTO meta VALUES ('started_at', ?)",
                                 (_stamp(None),))
        except BaseException:
            conn.close()
            raise
        return conn

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One transaction on a connection that is always closed afterwards.

        A damaged file is set aside wherever the damage shows. On opening, a new
        file takes over at once; during an operation the error still reaches the
        caller, and the next call starts the new file.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = self._connect()
        except sqlite3.DatabaseError as exc:
            if not _is_damage(exc):
                raise
            self._set_aside()
            conn = self._connect()
        try:
            with closing(conn), conn:
                yield conn
        except sqlite3.DatabaseError as exc:
            if _is_damage(exc):
                self._set_aside()
            raise

    def _is_damaged(self) -> bool:
        uri = f"{self._path.resolve().as_uri()}?mode=rw"  # never creates the file
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=self._timeout)) as conn:
                return conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        except sqlite3.DatabaseError as exc:
            return _is_damage(exc)

    def _set_aside(self) -> None:
        """Keep the damaged file for recovery and free its name."""
        # Look again first: another process may already have replaced the file,
        # or the error may have come from a different one (a backup target).
        if not self._is_damaged():
            return
        now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        stem = f"{self._path.stem}.corrupt-{now}"
        aside = self._path.with_name(f"{stem}.sqlite")
        number = 1
        while aside.exists():  # a rename on Linux would silently overwrite it
            number += 1
            aside = self._path.with_name(f"{stem}-{number}.sqlite")
        self._path.rename(aside)

    @property
    def started_at(self) -> datetime:
        with self._open() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'started_at'").fetchone()
        return datetime.fromisoformat(row["value"])

    # -- recordings --------------------------------------------------------

    def save(self, kind: str, slot: str, source: str, payload: Any, *,
             season: int | None = None, week: int | None = None,
             league_key: str = "", captured_at: datetime | None = None) -> bool:
        """Record `payload` unless this key is already recorded; the first save wins."""
        raw = _dumps(scrub(payload)).encode()
        sha = hashlib.sha256(raw).hexdigest()
        key = (kind, slot, source, league_key)
        with self._open() as conn:
            added = conn.execute(
                "INSERT OR IGNORE INTO recordings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*key, season, week, _stamp(captured_at), sha),
            ).rowcount
            if not added:
                return False
            stored = conn.execute("SELECT data FROM payloads WHERE sha256 = ?", (sha,)).fetchone()
            if stored is None or not _holds(stored["data"], raw):
                conn.execute("INSERT OR REPLACE INTO payloads VALUES (?, ?)",
                             (sha, zlib.compress(raw)))
            conn.execute(f"DELETE FROM problems WHERE {_KEY}", key)
        return True

    def save_change(self, kind: str, source: str, payload: Any, *, season: int,
                    league_key: str, at: datetime) -> bool:
        """Record `payload` under its time, unless it is the same as the last one."""
        latest = self.latest(kind, source, league_key)
        if latest is not None and latest.payload == scrub(payload):
            return False
        return self.save(kind, at.isoformat(timespec="microseconds"), source, payload,
                         season=season, league_key=league_key, captured_at=at)

    def has(self, kind: str, slot: str, source: str, league_key: str = "") -> bool:
        with self._open() as conn:
            return conn.execute(f"SELECT 1 FROM recordings WHERE {_KEY}",
                                (kind, slot, source, league_key)).fetchone() is not None

    def load(self, kind: str | None = None, *, slot: str | None = None,
             source: str | None = None, league_key: str | None = None,
             season: int | None = None, week: int | None = None) -> list[Recording]:
        """Matching recordings, oldest first. A filter left as None matches anything."""
        filters = {"kind": kind, "slot": slot, "source": source,
                   "league_key": league_key, "season": season, "week": week}
        used = {column: value for column, value in filters.items() if value is not None}
        where = " AND ".join(f"{column} = ?" for column in used) or "1"
        with self._open() as conn:
            rows = conn.execute(
                "SELECT r.*, p.data FROM recordings r JOIN payloads p USING (sha256) "
                f"WHERE {where} ORDER BY r.captured_at, r.rowid",
                tuple(used.values()),
            ).fetchall()
        return list(self._readable(rows))

    def latest(self, kind: str, source: str, league_key: str = "") -> Recording | None:
        """The last recording saved that can still be read."""
        with self._open() as conn:
            # Not by date, because the clock can have been wrong. And sorting a join
            # would pull every matching payload into memory first.
            rows = conn.execute(
                "SELECT * FROM recordings WHERE kind = ? AND source = ? AND league_key = ? "
                "ORDER BY rowid DESC",
                (kind, source, league_key),
            ).fetchall()
            for row in rows:
                stored = conn.execute("SELECT data FROM payloads WHERE sha256 = ?",
                                      (row["sha256"],)).fetchone()
                if stored is None:
                    continue
                found = next(self._readable([dict(row) | dict(stored)]), None)
                if found is not None:
                    return found
        return None

    def index(self, limit: int | None = None) -> list[Recording]:
        """What has been recorded, newest first, without reading any payload."""
        with self._open() as conn:
            rows = conn.execute(
                "SELECT *, NULL AS data FROM recordings "
                "ORDER BY captured_at DESC, rowid DESC LIMIT ?",
                (-1 if limit is None else limit,),
            ).fetchall()
        return [self._recording(row) for row in rows]

    def _readable(self, rows: Iterable[sqlite3.Row]) -> Iterator[Recording]:
        """Recordings for `rows`, leaving out any whose payload is beyond reading."""
        for row in rows:
            try:
                yield self._recording(row)
            except (zlib.error, ValueError) as exc:
                _log.warning("Skipping unreadable recording %s/%s/%s: %s",
                             row["kind"], row["slot"], row["source"], exc)

    @staticmethod
    def _recording(row: sqlite3.Row) -> Recording:
        data = row["data"]
        return Recording(
            kind=row["kind"], slot=row["slot"], source=row["source"],
            league_key=row["league_key"], season=row["season"], week=row["week"],
            captured_at=row["captured_at"],
            payload=None if data is None else json.loads(zlib.decompress(data)),
        )

    # -- problems ----------------------------------------------------------

    def note(self, kind: str, slot: str, source: str, league_key: str,
             status: str, detail: str, *, at: datetime | None = None) -> None:
        """Remember why something is not recorded. "missed" is final over "failed"."""
        key = (kind, slot, source, league_key)
        with self._open() as conn:
            conn.execute(
                "INSERT INTO problems SELECT ?, ?, ?, ?, ?, ?, ? "
                f"WHERE NOT EXISTS (SELECT 1 FROM recordings WHERE {_KEY}) "
                "ON CONFLICT (kind, slot, source, league_key) DO UPDATE SET "
                "status = excluded.status, detail = excluded.detail, "
                "updated_at = excluded.updated_at "
                "WHERE NOT (problems.status = 'missed' AND excluded.status = 'failed')",
                (*key, status, scrub(detail), _stamp(at), *key),
            )

    def problem(self, kind: str, slot: str, source: str,
                league_key: str = "") -> Problem | None:
        with self._open() as conn:
            row = conn.execute(f"SELECT * FROM problems WHERE {_KEY}",
                               (kind, slot, source, league_key)).fetchone()
        return Problem(**dict(row)) if row is not None else None

    def problems(self) -> list[Problem]:
        with self._open() as conn:
            rows = conn.execute(
                "SELECT * FROM problems ORDER BY updated_at DESC, rowid DESC").fetchall()
        return [Problem(**dict(row)) for row in rows]

    def clear_problem(self, kind: str, slot: str, source: str, league_key: str = "") -> None:
        with self._open() as conn:
            conn.execute(f"DELETE FROM problems WHERE {_KEY}", (kind, slot, source, league_key))

    # -- cache -------------------------------------------------------------

    def cache_put(self, key: str, value: Any, *, at: datetime | None = None) -> None:
        with self._open() as conn:
            conn.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)",
                         (key, _dumps(scrub(value)), _stamp(at)))

    def cache_get(self, key: str) -> tuple[Any, datetime] | None:
        with self._open() as conn:
            row = conn.execute("SELECT value, at FROM cache WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        return json.loads(row["value"]), datetime.fromisoformat(row["at"])

    # -- auction bids ------------------------------------------------------

    def add_bid(self, draft_id: str, *, player_id: str, amount: int, offering_slot: int,
                nominating_slot: int, passed_slots: list[int], seen_at: datetime) -> None:
        with self._open() as conn:
            conn.execute(
                "INSERT INTO bids VALUES (?, ?, ?, ?, ?, ?, ?)",
                (draft_id, player_id, amount, offering_slot, nominating_slot,
                 _dumps(list(passed_slots)), _stamp(seen_at)),
            )

    def bids(self, draft_id: str | None = None) -> list[dict]:
        with self._open() as conn:
            rows = conn.execute(
                "SELECT * FROM bids WHERE ?1 IS NULL OR draft_id = ?1 ORDER BY seen_at, rowid",
                (draft_id,),
            ).fetchall()
        return [dict(row) | {"passed_slots": json.loads(row["passed_slots"])} for row in rows]

    def bid_counts(self) -> dict[str, tuple[int, str]]:
        """For each draft with bids, how many there are and when the last one was seen."""
        with self._open() as conn:
            rows = conn.execute(
                "SELECT draft_id, COUNT(*), MAX(seen_at) FROM bids GROUP BY draft_id").fetchall()
        return {draft_id: (count, last) for draft_id, count, last in rows}

    # -- download ----------------------------------------------------------

    def backup(self, dest: Path) -> None:
        """A consistent copy, safe to take while recording continues."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as conn, closing(sqlite3.connect(dest)) as target:
            conn.backup(target)
