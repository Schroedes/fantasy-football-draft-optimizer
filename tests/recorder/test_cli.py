from __future__ import annotations

import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException

from ffdo.api import app as app_mod
from ffdo.api.store import LeagueStore
from ffdo.recorder import sources
from ffdo.recorder.__main__ import main
from ffdo.recorder.store import RECORDINGS_PATH, RecordingStore

from .test_runner import _league


@pytest.fixture
def feeds(monkeypatch):
    """A week 5 with a kickoff half an hour away, whatever today's date is."""
    now = datetime.now(timezone.utc)
    state = {"season": now.year, "week": 5, "season_type": "regular"}
    monkeypatch.setattr(sources, "nfl_state", lambda: state)
    monkeypatch.setattr(sources, "kickoffs",
                        lambda season, week: [now + timedelta(minutes=30)] if week == 5 else [])
    for name in ("sleeper_season", "sleeper_week", "espn_season", "espn_week"):
        monkeypatch.setattr(sources, name, lambda *args: {"players": []})
    return now.year


def _track(league):
    LeagueStore(Path("data") / "ffdo.db").upsert(league)


def test_run_saves_and_status_counts(feeds, capsys):
    assert main(["run"]) == 0
    saved = RecordingStore(RECORDINGS_PATH).index()
    assert saved
    assert capsys.readouterr().out == f"{len(saved)} recordings due, {len(saved)} saved\n"

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert f"weekly_projections: {len(saved)}" in out
    assert f"Last saved: {saved[0].captured_at}" in out


def test_run_asks_the_app_for_advice_and_status_lists_the_problem(feeds, monkeypatch, capsys):
    fake = FastAPI()

    @fake.get("/api/leagues/{league_key}/lineup")
    def lineup(league_key: str):
        raise HTTPException(502, detail="secret")

    monkeypatch.setattr(app_mod, "app", fake)
    _track(_league(f"sleeper:L1:{feeds}"))

    assert main(["run"]) == 0
    capsys.readouterr()
    assert main(["status"]) == 0

    out = capsys.readouterr().out
    problem = next(line for line in out.splitlines() if "lineup" in line)
    for part in ("weekly:", "app", "failed", "HTTPStatusError 502"):
        assert part in problem
    assert "secret" not in out


def test_status_before_anything_is_recorded(capsys):
    assert main(["status"]) == 0

    assert capsys.readouterr().out == "Nothing recorded yet.\n"


def test_draft_saves_both_sources_for_that_league(feeds, capsys):
    league = _league(f"sleeper:L1:{feeds}")
    _track(league)

    assert main(["draft", league.league_key]) == 0

    saved = RecordingStore(RECORDINGS_PATH).index()
    assert sorted(r.source for r in saved) == ["espn", "sleeper"]
    assert all(r.slot.startswith("draft:D1:") for r in saved)
    assert capsys.readouterr().out == "2 saved\n"


def test_draft_for_an_unknown_league(capsys):
    assert main(["draft", "sleeper:nope:2026"]) == 2

    assert "sleeper:nope:2026" in capsys.readouterr().err
    assert not RECORDINGS_PATH.exists()


@pytest.mark.parametrize("argv", [[], ["bogus"], ["run", "extra"], ["draft"], ["export"]])
def test_bad_usage(argv, capsys):
    assert main(argv) == 2

    assert "usage" in capsys.readouterr().err


def test_run_saves_a_lineup_page(feeds, monkeypatch):
    fake = FastAPI()
    page = {"diff": [], "swaps_suggested": 0}

    @fake.get("/api/leagues/{league_key}/lineup")
    def lineup(league_key: str):
        return page

    monkeypatch.setattr(app_mod, "app", fake)
    league = _league(f"sleeper:L1:{feeds}")
    _track(league)

    assert main(["run"]) == 0

    [saved] = RecordingStore(RECORDINGS_PATH).load("lineup")
    assert (saved.source, saved.league_key, saved.payload) == ("app", league.league_key, page)


@pytest.mark.parametrize("command", ["run", "draft"])
def test_a_command_that_cannot_even_note_its_failures_fails(feeds, monkeypatch, command):
    """The app sees only the exit code, so a full disk must not look like success."""
    league = _league(f"sleeper:L1:{feeds}")
    _track(league)

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    for method in ("save", "note", "cache_put"):
        monkeypatch.setattr(RecordingStore, method, full)

    with pytest.raises(sqlite3.OperationalError):
        main(["run"] if command == "run" else ["draft", league.league_key])


def test_export_writes_the_zip():
    assert main(["export", "out/season.zip"]) == 0

    with zipfile.ZipFile("out/season.zip") as archive:
        assert "recordings.sqlite" in archive.namelist()


def test_export_over_a_database_is_refused(capsys):
    _track(_league())
    before = Path("data/ffdo.db").read_bytes()

    assert main(["export", "data/ffdo.db"]) == 2

    assert "database" in capsys.readouterr().err
    assert Path("data/ffdo.db").read_bytes() == before
