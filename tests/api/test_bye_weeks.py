"""Bye weeks come from nflverse's schedule file, with the table in
`domain.constants` as the fallback when that file can't be used.

`fixtures/nflverse_games_2026.csv` is the real 2026 schedule (fetched
2026-12-23), cut down to the columns the parser reads.
"""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from ffdo.domain.constants import NFL_BYE_WEEKS
from ffdo.ingest import snapshot
from ffdo.ingest.client import V1
from tests.api.test_season_endpoint import _PLAYERS, _recording_client, _seed, _tracked

SCHEDULE_2026 = (Path(__file__).parent / "fixtures" / "nflverse_games_2026.csv").read_text(
    encoding="utf-8")


def _serve(monkeypatch, text):
    monkeypatch.setattr(app_mod, "_fetch_schedule_csv", lambda: text)


def test_every_2026_bye_week_in_the_fallback_table_matches_the_real_schedule():
    assert NFL_BYE_WEEKS[2026] == app_mod._parse_bye_weeks(SCHEDULE_2026, 2026)


def test_parsed_byes_cover_32_teams_under_sleepers_abbreviations():
    byes = app_mod._parse_bye_weeks(SCHEDULE_2026, 2026)
    sleeper_teams = {p.get("team") for p in snapshot.load("players_nfl").values()}
    assert len(byes) == 32
    assert set(byes) <= sleeper_teams
    assert byes["LAR"] == 11   # nflverse calls the Rams "LA"


def test_parse_rejects_a_schedule_with_games_missing():
    """A half-published file would otherwise give a team two "byes"."""
    lines = SCHEDULE_2026.splitlines()
    with pytest.raises(ValueError):
        app_mod._parse_bye_weeks("\n".join(lines[:200]), 2026)


def test_parse_rejects_a_season_that_is_not_in_the_file():
    with pytest.raises(ValueError):
        app_mod._parse_bye_weeks(SCHEDULE_2026, 2027)


def test_load_uses_the_live_schedule_over_the_table(monkeypatch):
    _serve(monkeypatch, SCHEDULE_2026.replace("2026", "2027"))
    assert app_mod._load_bye_weeks(2027)["LAR"] == 11


def test_load_falls_back_to_the_table_when_the_source_is_down(monkeypatch):
    def _down():
        raise httpx.ConnectError("down")
    monkeypatch.setattr(app_mod, "_fetch_schedule_csv", _down)
    assert app_mod._load_bye_weeks(2026) == NFL_BYE_WEEKS[2026]
    assert app_mod._load_bye_weeks(2027) == {}   # unknown, never guessed


@pytest.mark.parametrize("text", ["", "<html>not a csv</html>", "season,week\n2026,1\n",
                                  "season,game_type,home_team,away_team,week\n2026,REG,A,B\n"])
def test_load_falls_back_to_the_table_when_the_file_is_unreadable(monkeypatch, text):
    _serve(monkeypatch, text)
    assert app_mod._load_bye_weeks(2026) == NFL_BYE_WEEKS[2026]


def test_season_view_shows_the_real_bye_and_fetches_the_schedule_once(monkeypatch, tmp_path):
    calls = []

    def _fetch():
        calls.append(1)
        return SCHEDULE_2026
    monkeypatch.setattr(app_mod, "_fetch_schedule_csv", _fetch)
    _seed(monkeypatch, tmp_path, _tracked())
    players = {**_PLAYERS, "p_qb": {**_PLAYERS["p_qb"], "team": "LAR"}}
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient",
                        _recording_client({f"{V1}/players/nfl": players}))
    client = TestClient(create_app())
    for _ in range(2):
        body = client.get("/api/leagues/sleeper:L1:2026/season").json()
        qb = next(p for p in body["your_roster"]["players"] if p["player_id"] == "p_qb")
        assert qb["bye_week"] == 11
    assert len(calls) == 1
