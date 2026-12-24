from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import zipfile
import zlib
from contextlib import closing
from pathlib import Path

import pytest

from ffdo.api.draft_pick_ledger import DraftPickLedger
from ffdo.api.lineup_ledger import LineupLedger
from ffdo.api.store import LeagueStore
from ffdo.api.trade_ledger import TradeLedger
from ffdo.api.waiver_ledger import WaiverLedger
from ffdo.domain.models import DraftPickAsset, ProviderCredential, TradeTransaction
from ffdo.recorder.export import build_export
from ffdo.recorder.page import _KINDS
from ffdo.recorder.settings import league_settings
from ffdo.recorder.store import RecordingStore

from .test_runner import _league

LEDGERS = ("lineup_recommendation", "trade_record", "draft_pick_record", "waiver_record")
MEMBERS = {"recordings.sqlite", "leagues.json", "README.txt",
           *(f"ledgers/{name}.jsonl" for name in LEDGERS)}
SECRETS = ("secret-username", "{01234567-89AB-CDEF-0123-456789ABCDEF}", "secret-espn-s2",
           "secret-user-id", "Secret League Name", "secret-note")
KEY = "sleeper:L1:2026"


@pytest.fixture
def recordings(tmp_path):
    return tmp_path / "data" / "recordings.sqlite"


@pytest.fixture
def leagues_db(tmp_path):
    return tmp_path / "data" / "ffdo.db"


@pytest.fixture
def dest(tmp_path):
    return tmp_path / "out" / "export.zip"


def _seed_leagues(path):
    username, swid, espn_s2, user_id, league_name, note = SECRETS
    store = LeagueStore(path)
    store.upsert(_league(KEY, name=league_name, user_id=user_id,
                         raw_settings={"owner": username}))
    store.put_credential(ProviderCredential("espn", username, espn_s2, swid, "2026-09-01"))

    LineupLedger(path).record_if_absent(KEY, 2026, 1, {0: "p1", 1: None}, ("p2", None))
    trade = TradeTransaction(
        transaction_id="T1", season=2026, week=2, roster_a_id=1, roster_b_id=2,
        roster_a_gets=["p1"], roster_b_gets=["p2"],
        picks_to_a=[DraftPickAsset(2027, 1, None, 1, 2, note)], picks_to_b=[],
        traded_at_ms=123)
    TradeLedger(path).record_if_absent(KEY, trade, side_a_value=1.5, side_b_value=2.0,
                                       banked_a={"p1": 3.0}, banked_b={})
    DraftPickLedger(path).record_if_absent(
        KEY, draft_id="D1", pick_no=1, round=1, roster_id=3, player_id="p1", position="RB",
        amount=40, grade="GOOD", vor_at_pick=12.5, predicted_survival=None)
    WaiverLedger(path).record_if_absent(
        KEY, transaction_id="W1", season=2026, week=1, roster_id=3, add_player_id="p3",
        drop_player_id=None, recommended_bid=4.0, actual_bid=5, predicted_vor_gain=None,
        won=True)
    # A column added later must not get out just because it is there.
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in LEDGERS:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN extra TEXT")
            conn.execute(f"UPDATE {table} SET extra = ?", (note,))


def _rows(archive, name):
    return [json.loads(line) for line in archive.read(f"ledgers/{name}.jsonl").splitlines()]


def _inner_store(archive, folder):
    return RecordingStore(Path(archive.extract("recordings.sqlite", folder)))


def test_the_zip_holds_the_recordings_ledgers_and_leagues(recordings, leagues_db, dest, tmp_path):
    RecordingStore(recordings).save("weekly_projections", "weekly:2027:w01:fri", "espn",
                                    {"players": [1]}, season=2027, week=1)
    _seed_leagues(leagues_db)

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        assert sorted(archive.namelist()) == sorted(MEMBERS)
        [saved] = _inner_store(archive, tmp_path / "in").load("weekly_projections",
                                                              season=2027, week=1)
        assert saved.payload == {"players": [1]}
        readme = archive.read("README.txt").decode()
        assert 'load("weekly_projections", season=2027, week=1)' in readme
    assert list(dest.parent.iterdir()) == [dest]


def test_ledger_rows_keep_their_columns_with_json_decoded(recordings, leagues_db, dest):
    _seed_leagues(leagues_db)

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        [lineup] = _rows(archive, "lineup_recommendation")
        [trade] = _rows(archive, "trade_record")
        [pick] = _rows(archive, "draft_pick_record")
        [waiver] = _rows(archive, "waiver_record")
    assert lineup.pop("recorded_at")
    assert lineup == {
        "league_key": KEY, "season": 2026, "week": 1,
        "recommended_json": {"0": "p1", "1": None}, "actual_json": ["p2", None],
        "followed": None, "resolved_at": None,
    }
    assert trade.pop("recorded_at")
    assert trade == {
        "league_key": KEY, "transaction_id": "T1", "season": 2026, "week": 2,
        "roster_a_id": 1, "roster_b_id": 2,
        "roster_a_gets_json": ["p1"], "roster_b_gets_json": ["p2"],
        "picks_to_a_json": [{"season": 2027, "round": 1, "projected_slot": None,
                             "current_owner_roster_id": 1, "original_roster_id": 2}],
        "picks_to_b_json": [], "traded_at_ms": 123,
        "side_a_value_at_trade": 1.5, "side_b_value_at_trade": 2.0,
        "banked_a_json": {"p1": 3.0}, "banked_b_json": {},
    }
    assert pick.pop("recorded_at")
    assert pick == {
        "league_key": KEY, "draft_id": "D1", "pick_no": 1, "round": 1, "roster_id": 3,
        "player_id": "p1", "position": "RB", "amount": 40, "grade": "GOOD",
        "vor_at_pick": 12.5, "predicted_survival": None,
    }
    assert waiver.pop("recorded_at")
    assert waiver == {
        "league_key": KEY, "transaction_id": "W1", "season": 2026, "week": 1, "roster_id": 3,
        "add_player_id": "p3", "drop_player_id": None, "recommended_bid": 4.0,
        "actual_bid": 5, "predicted_vor_gain": None, "won": 1,
    }


def test_leagues_keep_only_the_listed_settings(recordings, leagues_db, dest):
    _seed_leagues(leagues_db)

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        assert json.loads(archive.read("leagues.json")) == [{
            "league_key": KEY, "provider": "sleeper", "season": 2026, "format": "redraft",
            "format_override": None, "draft_type": "auction", "draft_id": "D1",
            "num_teams": 12, "budget": 200, "rounds": 13,
            "roster_positions": ["QB", "RB", "BN"], "scoring_settings": {"rec": 0.5},
            "roster_id": 3, "is_mock": 0,
        }]


def test_no_member_holds_an_identity(recordings, leagues_db, dest, tmp_path):
    username, swid, espn_s2, user_id, _, _ = SECRETS
    _seed_leagues(leagues_db)
    RecordingStore(recordings).save(
        "lineup", "a", "app",
        {"username": username, "SWID": swid, "espn_s2": espn_s2, "user_id": user_id,
         "note": f"by {swid}"}, league_key=KEY)

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        contents = [archive.read(name) for name in archive.namelist()]
        inner = Path(archive.extract("recordings.sqlite", tmp_path / "in"))
    with closing(sqlite3.connect(inner)) as conn:
        blobs = [zlib.decompress(data) for data, in conn.execute("SELECT data FROM payloads")]
    assert blobs
    for secret in SECRETS:
        for content in contents + blobs:
            assert secret.encode() not in content


def test_leagues_and_recorded_settings_have_the_same_fields(recordings, leagues_db, dest):
    _seed_leagues(leagues_db)

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        [league] = json.loads(archive.read("leagues.json"))
    assert league == json.loads(json.dumps(league_settings(_league(KEY))))


def test_with_neither_database_it_writes_empty_files_and_creates_neither(
        recordings, leagues_db, dest, tmp_path):
    build_export(recordings, leagues_db, dest)

    assert not recordings.exists() and not leagues_db.exists()
    with zipfile.ZipFile(dest) as archive:
        assert sorted(archive.namelist()) == sorted(MEMBERS)
        assert archive.read("leagues.json") == b""
        assert all(archive.read(f"ledgers/{name}.jsonl") == b"" for name in LEDGERS)
        assert _inner_store(archive, tmp_path / "in").load() == []


def test_a_missing_table_gives_an_empty_file(recordings, leagues_db, dest):
    LineupLedger(leagues_db).record_if_absent(KEY, 2026, 1, {}, ())

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        assert len(_rows(archive, "lineup_recommendation")) == 1
        assert archive.read("leagues.json") == b""
        assert archive.read("ledgers/trade_record.jsonl") == b""


@pytest.mark.parametrize("already_there", [None, b"last week's export"])
def test_a_failure_partway_leaves_the_destination_alone(
        recordings, leagues_db, dest, already_there):
    _seed_leagues(leagues_db)
    with closing(sqlite3.connect(leagues_db)) as conn, conn:
        conn.execute("UPDATE waiver_record SET league_key = x'00'")  # JSON can't hold bytes
    if already_there:
        dest.parent.mkdir()
        dest.write_bytes(already_there)

    with pytest.raises(TypeError):
        build_export(recordings, leagues_db, dest)

    left = {p.name: p.read_bytes() for p in dest.parent.glob("*")}
    assert left == ({dest.name: already_there} if already_there else {})


def _claim(path, transaction_id):
    WaiverLedger(path).record_if_absent(
        KEY, transaction_id=transaction_id, season=2026, week=1, roster_id=3,
        add_player_id="p3", drop_player_id=None, recommended_bid=None, actual_bid=5,
        predicted_vor_gain=None, won=True)


def _claim_ids(recordings, leagues_db, dest):
    build_export(recordings, leagues_db, dest)
    with zipfile.ZipFile(dest) as archive:
        return [row["transaction_id"] for row in _rows(archive, "waiver_record")]


def test_a_guid_transaction_id_becomes_a_stable_stand_in(recordings, leagues_db, dest):
    guids = ["0f8fad5b-d9cb-469f-a165-70867728950e", "7c9e6679-7425-40de-944b-e07fc1f90ae7"]
    for transaction_id in (*guids, "1048912345678901234"):
        _claim(leagues_db, transaction_id)

    first = _claim_ids(recordings, leagues_db, dest)

    assert first == [hashlib.sha256(guid.encode()).hexdigest()[:16] for guid in guids] + [
        "1048912345678901234"]
    assert _claim_ids(recordings, leagues_db, dest) == first
    with zipfile.ZipFile(dest) as archive:
        for name in archive.namelist():
            assert not any(guid.encode() in archive.read(name) for guid in guids)


def test_ledger_values_are_scrubbed(recordings, leagues_db, dest):
    swid = SECRETS[1]
    LineupLedger(leagues_db).record_if_absent(KEY, 2026, 1, {0: swid}, (f"by {swid}",))

    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        [lineup] = _rows(archive, "lineup_recommendation")
    assert lineup["recommended_json"] == {"0": "removed"}
    assert lineup["actual_json"] == ["by removed"]


@pytest.mark.parametrize("spelling", ["absolute", "relative", "other case"])
@pytest.mark.parametrize("name", ["ffdo.db", "recordings.sqlite"])
def test_it_refuses_to_replace_a_database(recordings, leagues_db, name, spelling):
    _seed_leagues(leagues_db)
    RecordingStore(recordings).save("adp", "a", "espn", 1)
    target = recordings.parent / name
    before = target.read_bytes()
    dest = {"absolute": target, "relative": Path("data") / name,
            "other case": Path("DATA") / name.upper()}[spelling]
    if spelling == "other case" and os.path.normcase("A") == "A":
        pytest.skip("file names are case-sensitive here")

    with pytest.raises(ValueError, match="database"):
        build_export(recordings, leagues_db, dest)

    assert target.read_bytes() == before
    assert sorted(p.name for p in recordings.parent.iterdir()) == ["ffdo.db",
                                                                   "recordings.sqlite"]


def test_it_refuses_a_database_that_does_not_exist_yet(recordings, leagues_db):
    with pytest.raises(ValueError):
        build_export(recordings, leagues_db, leagues_db)

    assert not leagues_db.parent.exists()


def test_the_readme_explains_every_kind_the_page_names(recordings, leagues_db, dest):
    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        readme = archive.read("README.txt").decode()
    assert [kind for kind in _KINDS if kind not in readme] == []


def test_the_readme_names_files_that_were_set_aside(recordings, leagues_db, dest):
    recordings.parent.mkdir(parents=True)
    recordings.write_bytes(b"not a database" * 100)

    build_export(recordings, leagues_db, dest)

    [aside] = recordings.parent.glob("recordings.corrupt-*.sqlite")
    with zipfile.ZipFile(dest) as archive:
        assert sorted(archive.namelist()) == sorted(MEMBERS)
        readme = archive.read("README.txt").decode()
    assert "damaged" in readme and aside.name in readme
    assert str(recordings.parent) not in readme


def test_the_readme_says_nothing_of_damage_when_there_was_none(recordings, leagues_db, dest):
    build_export(recordings, leagues_db, dest)

    with zipfile.ZipFile(dest) as archive:
        assert "damaged" not in archive.read("README.txt").decode()
