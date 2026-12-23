from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from ffdo.recorder.scrub import scrub
from ffdo.recorder.store import RecordingStore

T0 = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "recordings.sqlite"


@pytest.fixture
def store(path):
    return RecordingStore(path)


def _count(path, table):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_save_then_load_returns_the_payload(store):
    assert store.save("projections", "wk1", "espn", {"a": [1, 2.5, None]},
                      season=2026, week=1, captured_at=T0) is True

    [rec] = store.load()

    assert rec.payload == {"a": [1, 2.5, None]}
    assert (rec.kind, rec.slot, rec.source, rec.league_key) == ("projections", "wk1", "espn", "")
    assert (rec.season, rec.week) == (2026, 1)
    assert rec.captured_at == T0.isoformat()


def test_load_filters_and_returns_oldest_first(store):
    store.save("adp", "late", "espn", 2, season=2026, week=2, captured_at=T0 + timedelta(days=1))
    store.save("adp", "early", "espn", 1, season=2026, week=1, captured_at=T0)
    store.save("advice", "early", "app", 3, league_key="L1", captured_at=T0)

    assert [r.payload for r in store.load("adp")] == [1, 2]
    assert [r.payload for r in store.load(slot="early")] == [1, 3]
    assert [r.payload for r in store.load(source="app")] == [3]
    assert [r.payload for r in store.load(league_key="L1")] == [3]
    assert [r.payload for r in store.load(season=2026, week=2)] == [2]


def test_has_latest_and_index(store):
    assert store.has("adp", "a", "espn") is False
    assert store.latest("adp", "espn") is None
    store.save("adp", "a", "espn", 1, captured_at=T0)
    store.save("adp", "b", "espn", 2, captured_at=T0 + timedelta(hours=1))

    assert store.has("adp", "a", "espn") is True
    assert store.has("adp", "a", "espn", "L1") is False
    assert store.latest("adp", "espn").payload == 2
    assert [(r.slot, r.payload) for r in store.index()] == [("b", None), ("a", None)]
    assert [r.slot for r in store.index(limit=1)] == ["b"]


def test_first_save_wins(store):
    store.save("adp", "a", "espn", "first")

    assert store.save("adp", "a", "espn", "second") is False
    assert [r.payload for r in store.load()] == ["first"]


def test_identical_payloads_are_stored_once(store, path):
    store.save("adp", "a", "espn", {"x": 1})
    store.save("adp", "b", "espn", {"x": 1})

    assert _count(path, "payloads") == 1
    assert len(store.load()) == 2


def test_saving_clears_an_earlier_failure(store):
    store.note("adp", "a", "espn", "", "failed", "timeout", at=T0)
    problem = store.problem("adp", "a", "espn")
    assert (problem.status, problem.detail, problem.updated_at) == ("failed", "timeout", T0.isoformat())

    store.save("adp", "a", "espn", 1)

    assert store.problem("adp", "a", "espn") is None
    assert store.problems() == []


def test_note_does_nothing_once_recorded(store):
    store.save("adp", "a", "espn", 1)

    store.note("adp", "a", "espn", "", "missed", "late")

    assert store.problems() == []


def test_missed_is_not_downgraded_to_failed(store):
    store.note("adp", "a", "espn", "", "failed", "timeout", at=T0)
    store.note("adp", "a", "espn", "", "missed", "window closed", at=T0 + timedelta(hours=1))
    store.note("adp", "a", "espn", "", "failed", "again", at=T0 + timedelta(hours=2))

    [problem] = store.problems()

    assert (problem.status, problem.detail) == ("missed", "window closed")


def test_problems_are_newest_first(store):
    store.note("adp", "old", "espn", "", "failed", "x", at=T0)
    store.note("adp", "new", "espn", "", "failed", "x", at=T0 + timedelta(hours=1))

    assert [p.slot for p in store.problems()] == ["new", "old"]


def test_reopening_keeps_started_at_and_data(path):
    first = RecordingStore(path)
    started = first.started_at
    first.save("adp", "a", "espn", 1)

    again = RecordingStore(path)

    assert started.tzinfo is not None
    assert again.started_at == started
    assert [r.payload for r in again.load()] == [1]


@pytest.mark.parametrize("damage", ["not a database", "malformed"])
def test_damaged_file_is_set_aside_and_recording_continues(path, damage):
    path.parent.mkdir(parents=True)
    if damage == "not a database":
        path.write_bytes(b"not a database" * 100)
    else:
        RecordingStore(path).save("adp", "old", "espn", 0)
        data = bytearray(path.read_bytes())
        data[100:4096] = b"\xff" * 3996  # keep the file header, wreck the schema page
        path.write_bytes(bytes(data))
    damaged = path.read_bytes()
    store = RecordingStore(path)

    assert store.save("adp", "a", "espn", 1) is True

    [aside] = path.parent.glob("recordings.corrupt-*.sqlite")
    assert aside.read_bytes() == damaged
    assert [r.payload for r in store.load()] == [1]


def test_locked_file_is_not_treated_as_damaged(path):
    RecordingStore(path).save("adp", "a", "espn", 1)
    with closing(sqlite3.connect(path)) as other:
        other.execute("BEGIN EXCLUSIVE")

        with pytest.raises(sqlite3.OperationalError):
            RecordingStore(path, timeout=0.1).save("adp", "b", "espn", 2)

    assert list(path.parent.glob("recordings.corrupt-*")) == []
    assert path.exists()


def test_scrub_returns_a_new_object_and_normalises_types():
    original = {1: ("a", "x 01234567-89ab-cdef-0123-456789abcdef y"), "user_id": "u"}

    assert scrub(original) == {"1": ["a", "x removed y"]}
    assert original["user_id"] == "u"


def test_saved_payload_has_no_identities(store):
    dropped = ["user_id", "owner_id", "co_owners", "picked_by", "creator", "creators",
               "consenter_ids", "offering_user_id", "nominating_user_id", "display_name",
               "username", "team_name", "via_team_name", "avatar", "swid", "SWID",
               "espn_s2", "members", "owners", "primaryOwner", "memberId"]
    payload = {
        "teams": [{key: f"secret-{key}" for key in dropped} | {"name": "Test Player"}],
        "note": "by {01234567-89AB-CDEF-0123-456789ABCDEF}",
    }

    store.save("advice", "a", "app", payload)
    text = json.dumps(store.load()[0].payload)

    for key in dropped:
        assert f"secret-{key}" not in text
    assert "01234567" not in text
    assert '"name": "Test Player"' in text


def test_problem_details_and_cache_are_scrubbed(store):
    store.note("adp", "a", "espn", "", "failed", "401 for {01234567-89AB-CDEF-0123-456789ABCDEF}")
    store.cache_put("k", {"owner_id": "secret", "n": 1})

    assert store.problem("adp", "a", "espn").detail == "401 for removed"
    assert store.cache_get("k")[0] == {"n": 1}


def test_bids_round_trip_in_order(store):
    for amount, seen_at in ((7, T0 + timedelta(seconds=5)), (5, T0)):
        store.add_bid("d1", player_id="p1", amount=amount, offering_slot=2,
                      nominating_slot=1, passed_slots=[3, 4], seen_at=seen_at)
    store.add_bid("d2", player_id="p2", amount=1, offering_slot=1,
                  nominating_slot=1, passed_slots=[], seen_at=T0)

    assert store.bids("d1") == [
        {"draft_id": "d1", "player_id": "p1", "amount": amount, "offering_slot": 2,
         "nominating_slot": 1, "passed_slots": [3, 4], "seen_at": seen_at.isoformat()}
        for amount, seen_at in ((5, T0), (7, T0 + timedelta(seconds=5)))
    ]
    assert len(store.bids()) == 3


def test_backup_is_readable(store, tmp_path):
    store.save("adp", "a", "espn", {"x": 1})
    dest = tmp_path / "out" / "copy.sqlite"

    store.backup(dest)

    assert [r.payload for r in RecordingStore(dest).load()] == [{"x": 1}]


def test_cache_round_trip(store):
    assert store.cache_get("schedule") is None
    store.cache_put("schedule", [1], at=T0)
    store.cache_put("schedule", [2], at=T0 + timedelta(days=1))

    assert store.cache_get("schedule") == ([2], T0 + timedelta(days=1))
