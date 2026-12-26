"""The forecast's way into the lineup: `_weather_by_team` and what reads it."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from tests.api.test_lineup_endpoint import _seed, _star_out, _tracked

LEAGUE = "/api/leagues/sleeper:L1:2026"


def _kickoff_in(monkeypatch, hours):
    """p_other's team plays outdoors, that far from now."""
    kickoff = datetime.now(UTC) + timedelta(hours=hours)
    day, clock = kickoff.astimezone(ZoneInfo("America/New_York")).strftime(
        "%Y-%m-%d %H:%M").split()
    monkeypatch.setattr(app_mod, "_fetch_schedule_csv", lambda: (
        "season,game_type,week,gameday,gametime,away_team,home_team,location,roof,stadium_id\n"
        f"2026,REG,10,{day},{clock},DDD,CCC,Home,outdoors,PHI00\n"))


def _forecast(monkeypatch, rain, gust):
    asked = []

    def _fetch(games):
        asked.append([g.teams for g in games])
        first = int(datetime.now(UTC).timestamp()) // 3600 * 3600 - 24 * 3600
        hours = range(96)
        return [{"hourly": {"time": [first + 3600 * n for n in hours],
                            "precipitation": [rain / 3] * 96,
                            "wind_gusts_10m": [gust] * 96}} for _ in games]
    monkeypatch.setattr("ffdo.ingest.weather.fetch", _fetch)
    return asked


@pytest.fixture
def league(monkeypatch, tmp_path):
    # Nobody is out here: the backs are p_star (starting, 7.6) and p_other (8.0).
    extra = _star_out()
    [week] = [url for url in extra if url.endswith("/2026/10")]
    extra[week] = [
        {**row, "player": {"injury_status": None},
         "stats": {"rush_yd": {"p_star": 76, "p_backup": 10, "p_other": 80}[row["player_id"]]}}
        if row["player_id"] in ("p_star", "p_backup", "p_other") else row
        for row in extra[week]]
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra=extra)


def _rb_row(client):
    body = client.get(f"{LEAGUE}/lineup").json()
    return next(d for d in body["diff"] if d["slot_label"] == "RB")


def test_rain_changes_who_should_start(monkeypatch, league):
    row = _rb_row(TestClient(create_app()))
    assert (row["status"], row["optimal"]["name"]) == ("suggested_swap", "The Other")

    _kickoff_in(monkeypatch, 5)
    _forecast(monkeypatch, rain=6, gust=10)
    client = TestClient(create_app())
    assert _rb_row(client)["status"] == "match"      # 8.0 is now 7.2
    home = client.get(f"{LEAGUE}/home-summary").json()
    assert next(r for r in home["starters"] if r["slot_label"] == "RB")["swap_to"] is None


def test_the_lineup_says_whose_projection_the_weather_lowered(monkeypatch, league):
    _kickoff_in(monkeypatch, 5)
    _forecast(monkeypatch, rain=1.6, gust=10)        # 4% off: 7.7, still ahead
    row = _rb_row(TestClient(create_app()))
    assert (row["optimal"]["name"], row["optimal"]["lowered_by"]) == ("The Other", "rain")
    assert row["current"]["lowered_by"] is None


def test_a_game_more_than_a_day_away_is_not_asked_about(monkeypatch, league):
    _kickoff_in(monkeypatch, 30)
    asked = _forecast(monkeypatch, rain=6, gust=10)
    assert _rb_row(TestClient(create_app()))["status"] == "suggested_swap"
    assert asked == []


def test_one_forecast_serves_every_page(monkeypatch, league):
    _kickoff_in(monkeypatch, 5)
    asked = _forecast(monkeypatch, rain=6, gust=10)
    client = TestClient(create_app())
    for page in ("lineup", "home-summary", "lineup"):
        assert client.get(f"{LEAGUE}/{page}").status_code == 200
    assert asked == [[("CCC", "DDD")]]


def test_without_a_forecast_the_projections_stand(monkeypatch, league, caplog):
    _kickoff_in(monkeypatch, 5)

    def _down(games):
        raise httpx.ReadTimeout("slow")
    monkeypatch.setattr("ffdo.ingest.weather.fetch", _down)
    with caplog.at_level(logging.WARNING, logger="ffdo.api"):
        assert _rb_row(TestClient(create_app()))["status"] == "suggested_swap"
    assert "weather: forecast failed" in caplog.text
