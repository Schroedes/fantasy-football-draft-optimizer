"""Packs the recordings and the app's ledgers into one zip to download.

The league database also holds the user's ESPN cookies and account names, and
the zip gets copied around. So only the tables and columns listed here are read:
a column added to the app later stays out until someone adds it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from ffdo.recorder.scrub import scrub
from ffdo.recorder.store import RecordingStore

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
_LEAGUE_COLUMNS = (
    "league_key", "provider", "season", "format", "format_override", "draft_type", "draft_id",
    "num_teams", "budget", "rounds", "roster_positions", "scoring_settings", "roster_id",
    "is_mock")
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
  leagues.json       the settings of each tracked league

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
  draft_board         the app's draft advice, at each number of picks made (app)
  draft_picks         the final picks of a draft (sleeper, espn)
  lineup_seen         the lineup advice you were shown; the slot is a UTC time (app)
  waivers_seen        the waiver advice you were shown; the slot is a UTC time (app)

The problems table can also name nfl_state or kickoffs: the season calendar or
the game times could not be fetched.

The bids table holds the high bids seen during a Sleeper auction.

Things to know
  - A source is never filled in late. The problems table says what was not saved:
    "failed" can still be retried, while "missed" means the time passed with
    nothing saved, and it was never filled in later. Final picks are different:
    they are fetched after the draft.
  - In a saved lineup page the "ledger" block was made up by the recording run, so
    ignore it. lineup_seen and waivers_seen are what you were actually shown.
  - Sleeper mock picks have no roster_id, so use draft_slot with slot_to_roster_id.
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


def _app_files(leagues_db: Path) -> dict[str, str]:
    """The zip members that come from the app's database, which is never changed."""
    # Without a database, an empty one in memory stands in, so none is created.
    source = (f"{leagues_db.resolve().as_uri()}?mode=ro" if leagues_db.exists()
              else ":memory:")
    with closing(sqlite3.connect(source, uri=True)) as conn:
        files = {
            f"ledgers/{table}.jsonl": "".join(
                json.dumps(scrub(row)) + "\n" for row in _rows(conn, table, columns))
            for table, columns in _LEDGERS.items()
        }
        leagues = _rows(conn, "tracked_league", _LEAGUE_COLUMNS)
    files["leagues.json"] = json.dumps(leagues, indent=2) if leagues else ""
    return files


def build_export(recordings: Path, leagues_db: Path, dest: Path) -> None:
    """Write the zip to `dest`, which is only replaced once the zip is complete."""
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
            archive.writestr("README.txt", _README)
        os.replace(archive_path, dest)
