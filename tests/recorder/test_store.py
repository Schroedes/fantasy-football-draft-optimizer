from __future__ import annotations

import json
import sqlite3
import zlib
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


def test_the_latest_is_the_last_one_saved_even_if_the_clock_was_wrong(store):
    store.save("adp", "a", "espn", 1, captured_at=T0 + timedelta(days=30))
    store.save("adp", "b", "espn", 2, captured_at=T0)

    assert store.latest("adp", "espn").payload == 2


def test_bid_counts(store):
    assert store.bid_counts() == {}
    for draft_id, minute in (("D1", 0), ("D2", 1), ("D1", 2)):
        store.add_bid(draft_id, player_id="p1", amount=1, offering_slot=1, nominating_slot=1,
                      passed_slots=[], seen_at=T0 + timedelta(minutes=minute))

    assert store.bid_counts() == {
        "D1": (2, (T0 + timedelta(minutes=2)).isoformat()),
        "D2": (1, (T0 + timedelta(minutes=1)).isoformat())}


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


def test_clear_problem_removes_only_that_one(store):
    store.note("kickoffs", "a", "espn", "", "failed", "x")
    store.note("kickoffs", "a", "espn", "L1", "failed", "x")

    store.clear_problem("kickoffs", "a", "espn")
    store.clear_problem("kickoffs", "never noted", "espn")

    assert [p.league_key for p in store.problems()] == ["L1"]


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


def _wreck_root_page(path, table):
    """Fill the root page of `table` with 0xFF, leaving the rest of the file readable."""
    with closing(sqlite3.connect(path)) as conn:
        size = conn.execute("PRAGMA page_size").fetchone()[0]
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?",
                            (table,)).fetchone()[0]
    data = bytearray(path.read_bytes())
    data[(root - 1) * size:root * size] = b"\xff" * size
    path.write_bytes(bytes(data))
    return bytes(data)


@pytest.mark.parametrize("table", ["recordings", "payloads"])
def test_damage_found_by_a_query_sets_the_file_aside(store, path, table):
    for i in range(300):
        store.save("adp", f"slot-{i}", "espn", {"i": i})
    damaged = _wreck_root_page(path, table)

    with pytest.raises(sqlite3.DatabaseError):
        store.save("adp", "next", "espn", 1)

    assert store.save("adp", "next", "espn", 1) is True
    [aside] = path.parent.glob("recordings.corrupt-*.sqlite")
    assert aside.read_bytes() == damaged


def test_damage_found_while_reading_rows_sets_the_file_aside(store, path):
    for i in range(300):
        store.save("adp", f"slot-{i}", "espn", {"i": i})
    _wreck_root_page(path, "recordings")

    with pytest.raises(sqlite3.DatabaseError):
        store.latest("adp", "espn")

    assert store.latest("adp", "espn") is None
    assert len(list(path.parent.glob("recordings.corrupt-*.sqlite"))) == 1


@pytest.mark.parametrize("bad", [b"not zlib", zlib.compress(b"not json"), zlib.compress(b"\xff")])
def test_an_unreadable_payload_is_skipped_with_a_warning(store, path, caplog, bad):
    store.save("adp", "good", "espn", 1, captured_at=T0)
    store.save("adp", "bad", "espn", 2, captured_at=T0 + timedelta(hours=1))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE payloads SET data = ? WHERE sha256 = "
                     "(SELECT sha256 FROM recordings WHERE slot = 'bad')", (bad,))

    assert [r.slot for r in store.load()] == ["good"]
    assert store.latest("adp", "espn").slot == "good"
    assert "adp/bad/espn" in caplog.text


def test_setting_aside_never_overwrites_an_earlier_damaged_file(path, monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return T0

    monkeypatch.setattr("ffdo.recorder.store.datetime", Frozen)
    path.parent.mkdir(parents=True)
    store = RecordingStore(path)
    for content in (b"first damage " * 100, b"second damage " * 100):
        path.write_bytes(content)
        store.save("adp", "a", "espn", 1)

    asides = path.parent.glob("recordings.corrupt-*.sqlite")
    assert sorted(p.read_bytes()[:5] for p in asides) == [b"first", b"secon"]


def test_a_healthy_file_is_not_set_aside_for_damage_elsewhere(store, path, tmp_path):
    """The re-check also covers a second process that saw the old, damaged file."""
    store.save("adp", "a", "espn", 1)
    dest = tmp_path / "junk.sqlite"
    dest.write_bytes(b"not a database" * 100)

    with pytest.raises(sqlite3.DatabaseError):
        store.backup(dest)

    assert list(path.parent.glob("recordings.corrupt-*")) == []
    assert store.has("adp", "a", "espn")


def test_a_database_error_without_a_code_is_passed_on(store, monkeypatch):
    def fail():
        raise sqlite3.DatabaseError("from a wrapper")

    monkeypatch.setattr(store, "_connect", fail)

    with pytest.raises(sqlite3.DatabaseError, match="from a wrapper"):
        store.has("adp", "a", "espn")


def test_latest_reads_no_more_payloads_than_it_needs(store, monkeypatch):
    for i in range(3):
        store.save("adp", f"slot-{i}", "espn", i, captured_at=T0 + timedelta(hours=i))
    statements = []
    connect = store._connect

    def traced():
        conn = connect()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(store, "_connect", traced)

    assert store.latest("adp", "espn").payload == 2
    [read] = [sql for sql in statements if "FROM payloads" in sql or "JOIN payloads" in sql]
    assert "ORDER BY" not in read  # sorting would pull every matching blob first


@pytest.mark.parametrize("bad", [b"not zlib", zlib.compress(b"not json")])
def test_saving_identical_content_repairs_an_unreadable_payload(store, path, bad):
    store.save("adp", "a", "espn", {"x": 1}, captured_at=T0)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE payloads SET data = ?", (bad,))

    store.save("adp", "b", "espn", {"x": 1}, captured_at=T0 + timedelta(hours=1))

    assert [r.payload for r in store.load()] == [{"x": 1}, {"x": 1}]
