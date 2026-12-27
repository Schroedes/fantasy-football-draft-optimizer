from datetime import UTC, datetime

import httpx
import pytest

from ffdo.engine.weather import GameWeather
from ffdo.ingest.weather import OutdoorGame, fetch, outdoor_games, parse

HEADER = ("season,game_type,week,gameday,gametime,away_team,home_team,location,"
          "roof,stadium_id\n")
PHILADELPHIA = OutdoorGame(("PHI", "HOU"), datetime(2026, 12, 25, 1, 15, tzinfo=UTC),
                           (39.901, -75.168))


def test_only_this_weeks_games_without_a_roof_are_found():
    found = outdoor_games(
        HEADER
        + "2026,REG,16,2026-12-24,20:15,HOU,PHI,Home,outdoors,PHI00\n"
        + "2026,REG,16,2026-12-25,20:15,LA,SEA,Home,outdoors,SEA00\n"
        + "2026,REG,16,2026-12-26,20:00,WAS,MIN,Home,dome,MIN01\n"
        + "2026,REG,16,2026-12-27,13:00,TB,ATL,Home,,ATL97\n"
        + "2026,REG,15,2026-12-20,13:00,NYJ,BUF,Home,outdoors,BUF00\n"
        + "2025,REG,16,2025-12-21,13:00,NYJ,BUF,Home,outdoors,BUF00\n"
        # In London, but listed with Jacksonville's stadium.
        + "2026,REG,16,2026-12-27,09:30,PHI,JAX,Neutral,outdoors,JAX00\n",
        2026, 16)
    assert found[0] == PHILADELPHIA
    assert [g.teams for g in found] == [("PHI", "HOU"), ("SEA", "LAR")]


def test_kickoff_follows_daylight_saving():
    [game] = outdoor_games(
        HEADER + "2026,REG,2,2026-09-20,13:00,NYJ,BUF,Home,outdoors,BUF00\n", 2026, 2)
    assert game.kickoff == datetime(2026, 9, 20, 17, tzinfo=UTC)


def _place(first_hour, rain, gusts):
    start = int(first_hour.timestamp())
    return {"hourly": {"time": [start + 3600 * n for n in range(len(rain))],
                       "precipitation": rain, "wind_gusts_10m": gusts}}


def test_weather_is_the_three_hours_from_kickoff():
    # Kickoff at 01:15 rounds to 01:00, and the rain stamped 02:00 fell after it.
    place = _place(datetime(2026, 12, 25, 1, tzinfo=UTC),
                   [9.0, 1.0, 2.0, 2.5, 9.0], [50.0, 22.0, 50.0, 50.0, 50.0])
    weather = GameWeather(rain_mm=5.5, gust_mph=22.0)
    assert parse(place, [PHILADELPHIA]) == {"PHI": weather, "HOU": weather}
    assert parse([place], [PHILADELPHIA]) == {"PHI": weather, "HOU": weather}


def test_a_game_the_forecast_does_not_cover_is_left_out():
    place = _place(datetime(2026, 12, 25, 1, tzinfo=UTC),
                   [0.0, 1.0, None, 2.5], [5.0, 5.0, 5.0, 5.0])
    assert parse(place, [PHILADELPHIA]) == {}


def test_a_short_answer_is_refused():
    with pytest.raises(ValueError, match="asked for 1 forecasts, got 0"):
        parse([], [PHILADELPHIA])


def test_a_slow_answer_is_asked_for_once_more(monkeypatch):
    calls = []

    def _get(url, *, timeout, params):
        calls.append(params["latitude"])
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", _get)
    assert fetch([PHILADELPHIA]) == {"ok": True}
    assert calls == ["39.901", "39.901"]
