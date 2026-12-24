"""Packs the recordings and the app's ledgers into one zip to download.

The league database also holds the user's ESPN cookies and account names, and
the zip gets copied around. So only the tables and columns listed here are read:
a column added to the app later stays out until someone adds it.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from ffdo.recorder.scrub import scrub
from ffdo.recorder.settings import LEAGUE_FIELDS
from ffdo.recorder.store import RecordingStore, set_aside_files

_LEDGERS = {
    "lineup_recommendation": (
        "league_key", "season", "week", "recommended_json", "actual_json", "recorded_at",
        "followed", "resolved_at"),
    "trade_record": (
        "league_key", "transaction_id", "season", "week", "roster_a_id", "roster_b_id",
        "roster_a_gets_json", "roster_b_gets_json", "picks_to_a_json", "picks_to_b_json",
        "traded_at_ms", "side_a_value_at_trade", "side_b_value_at_trade", "banked_a_json",
        "banked_b_json", "recorded_at"),
    "draft_pick_record": (
        "league_key", "draft_id", "pick_no", "round", "roster_id", "player_id", "position",
        "amount", "grade", "vor_at_pick", "predicted_survival", "recorded_at"),
    "waiver_record": (
        "league_key", "transaction_id", "season", "week", "roster_id", "add_player_id",
        "drop_player_id", "recommended_bid", "actual_bid", "predicted_vor_gain", "won",
        "recorded_at"),
}
_JSON_COLUMNS = frozenset({
    "recommended_json", "actual_json", "roster_a_gets_json", "roster_b_gets_json",
    "picks_to_a_json", "picks_to_b_json", "banked_a_json", "banked_b_json",
    "roster_positions", "scoring_settings"})

_README = """\
Fantasy football recordings. All times are UTC.

Keep this in the repository's data/research/ folder, which git ignores.

Files
  recordings.sqlite  what was saved as the season happened
  ledgers/*.jsonl    the app's own records of lineups, trades, draft picks and waivers
  leagues.json       the settings of each tracked league, as they are now

To read the recordings:

  from pathlib import Path
  from ffdo.recorder.store import RecordingStore

  RecordingStore(Path("recordings.sqlite")).load("weekly_projections", season=2027, week=1)

Kinds of recording (with their sources)
  season_projections  season projections and ADP (sleeper, espn)
  weekly_projections  one week's projections (sleeper, espn)
  lineup              the app's lineup advice on Fridays and before games (app)
  waivers             the app's waiver advice in the evening (app)
  claims              waiver claims, losing bids included (sleeper)
  draft_board         the app's draft advice, for the players still available: the
                      first board shown at each number of picks made on a recording
                      day; the slot is draft ID:recording day:picks made (app)
  draft_picks         the final picks of a draft (sleeper, espn)
  lineup_seen         the lineup advice you were shown; the slot is a UTC time (app)
  waivers_seen        the waiver advice you were shown; the slot is a UTC time (app)
  league_settings     the same fields as leagues.json, mock drafts included, saved when
                      they changed; for a draft, use the last one before its final picks (app)

A recording day begins at 16:00 UTC, so that a US evening falls within one day. It
is named after the date on which it begins.

The problems table can also name nfl_state or kickoffs: the season calendar or
the game times could not be fetched.

The bids table holds the high bids seen during a Sleeper auction, while its board
was open. Its slots are draft slots.

Which team is yours
  - your_roster_id in a draft_board is the roster_id of your own team in
    draft_picks. It is null when the app did not know it. In a mock draft that is
    so until you have made a pick, so take it from a later board.
  - Sleeper mock picks have no roster_id. Look up their draft_slot in the
    slot_to_roster_id of the same draft_picks recording, which gives a roster_id to
    compare with your_roster_id. Do the same for the slots in the bids table.

Things to know
  - A source is never filled in late. The problems table says what was not saved:
    "failed" can be retried while its time window is open, while "missed" means
    the time passed with nothing saved, and it was never filled in later. Final
    picks are different: they are fetched after the draft.
  - In a saved lineup page the "ledger" block was made up by the recording run, so
    ignore it. lineup_seen and waivers_seen are what you were actually shown.
  - A transaction_id that held a GUID (ESPN's) is replaced by a short hash of it.
  - ESPN's projections and draft picks use ESPN's own player IDs, while everything
    else uses Sleeper's. Match players by name and position. In ESPN's projections
    pos is a number (1 QB, 2 RB, 3 WR, 4 TE, 5 K, 16 DEF). ESPN's picks have only
    the ID; that day's ESPN season_projections have the name that goes with it.
  - ESPN's waiver claims are not recorded.
  - No names of members, leagues or teams are in here. But the league keys hold the
    league IDs, and anyone can look up a Sleeper league by its ID and see its members' names. So
    be careful about who you share this zip with.
"""


def _rows(conn: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> list[dict]:
    """The listed columns of every row; a missing table or column is left out."""
    present = {column[1] for column in conn.execute(f"PRAGMA table_info({table})")}
    kept = [column for column in columns if column in present]
    if not kept:
        return []
    return [
        {name: json.loads(value) if name in _JSON_COLUMNS and value is not None else value
         for name, value in zip(kept, row)}
        for row in conn.execute(f"SELECT {', '.join(kept)} FROM {table}")
    ]


def _scrubbed(row: dict) -> dict:
    """`scrub`, except that a row keeps a key to match it between exports."""
    clean = scrub(row)
    key = row.get("transaction_id")
    # ESPN's are GUIDs, which scrub removes; a hash is as unique without being one.
    if key is not None and clean["transaction_id"] != key:
        clean["transaction_id"] = hashlib.sha256(key.encode()).hexdigest()[:16]
    return clean


def _app_files(leagues_db: Path) -> dict[str, str]:
    """The zip members that come from the app's database, which is never changed."""
    # Without a database, an empty one in memory stands in, so none is created.
    source = (f"{leagues_db.resolve().as_uri()}?mode=ro" if leagues_db.exists()
              else ":memory:")
    with closing(sqlite3.connect(source, uri=True)) as conn:
        files = {
            f"ledgers/{table}.jsonl": "".join(
                json.dumps(_scrubbed(row)) + "\n" for row in _rows(conn, table, columns))
            for table, columns in _LEDGERS.items()
        }
        leagues = _rows(conn, "tracked_league", LEAGUE_FIELDS)
    files["leagues.json"] = json.dumps(leagues, indent=2) if leagues else ""
    return files


def _same_file(one: Path, other: Path) -> bool:
    # normcase, because Windows ignores case even for a file that doesn't exist yet.
    return os.path.normcase(one.resolve()) == os.path.normcase(other.resolve())


def _readme(recordings: Path) -> str:
    """The README, naming any damaged recordings files the store has set aside."""
    aside = set_aside_files(recordings)
    if not aside:
        return _README
    return (f"{_README}\nA damaged recordings file was set aside on the device and is not in "
            f"this zip: {', '.join(aside)}\n")


def build_export(recordings: Path, leagues_db: Path, dest: Path) -> None:
    """Write the zip to `dest`, which is only replaced once the zip is complete."""
    if _same_file(dest, recordings) or _same_file(dest, leagues_db):
        raise ValueError(f"{dest} is a database; export to another file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        copy = Path(folder) / "recordings.sqlite"
        source = recordings if recordings.exists() else Path(folder) / "none.sqlite"
        RecordingStore(source).backup(copy)
        archive_path = Path(folder) / "export.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(copy, "recordings.sqlite")
            for name, text in _app_files(leagues_db).items():
                archive.writestr(name, text)
            archive.writestr("README.txt", _readme(recordings))
        os.replace(archive_path, dest)
