"""The forecast at each outdoor game, from Open-Meteo (free, no key).

nflverse's schedule file says where and when each game is played and whether
it has a roof. Retractable roofs count as closed: they open for good weather.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx

from ffdo.engine.weather import GameWeather

_URL = "https://api.open-meteo.com/v1/forecast"
_EASTERN = ZoneInfo("America/New_York")    # nflverse's kickoff times
_TEAMS: Final[dict[str, str]] = {"LA": "LAR"}   # nflverse -> Sleeper
_HOUR = 3600

# nflverse's stadium id -> latitude, longitude, for stadiums without a roof.
STADIUMS: Final[dict[str, tuple[float, float]]] = {
    "BAL00": (39.278, -76.623), "BOS00": (42.091, -71.264), "BUF00": (42.774, -78.787),
    "CAR00": (35.226, -80.853), "CHI98": (41.862, -87.617), "CIN00": (39.095, -84.516),
    "CLE00": (41.506, -81.699), "DEN00": (39.744, -105.020), "GNB00": (44.501, -88.062),
    "JAX00": (30.324, -81.637), "KAN00": (39.049, -94.484), "MIA00": (25.958, -80.239),
    "NAS00": (36.166, -86.771), "NYC01": (40.813, -74.074), "PHI00": (39.901, -75.168),
    "PIT00": (40.447, -80.016), "SEA00": (47.595, -122.332), "SFO01": (37.403, -121.970),
    "TAM00": (27.976, -82.503), "WAS00": (38.908, -76.864),
    "LON00": (51.556, -0.280), "LON02": (51.604, -0.066), "MEX00": (19.303, -99.151),
}


@dataclass(frozen=True, slots=True)
class OutdoorGame:
    teams: tuple[str, str]
    kickoff: datetime
    place: tuple[float, float]


def outdoor_games(schedule_csv: str, season: int, week: int) -> list[OutdoorGame]:
    """That week's games without a roof, at a stadium we can place."""
    found = []
    for row in csv.DictReader(io.StringIO(schedule_csv)):
        if (row["season"] != str(season) or row["week"] != str(week)
                or row["game_type"] != "REG" or row["roof"] != "outdoors"
                or row["stadium_id"] not in STADIUMS or not row["gametime"]):
            continue
        # The file keeps the home team's stadium id for some games abroad.
        if row["location"] == "Neutral" and not row["stadium_id"].startswith(("LON", "MEX")):
            continue
        kickoff = datetime.fromisoformat(f"{row['gameday']} {row['gametime']}")
        found.append(OutdoorGame(
            teams=(_TEAMS.get(row["home_team"], row["home_team"]),
                   _TEAMS.get(row["away_team"], row["away_team"])),
            kickoff=kickoff.replace(tzinfo=_EASTERN).astimezone(UTC),
            place=STADIUMS[row["stadium_id"]]))
    return found


def fetch(games: Sequence[OutdoorGame]) -> Any:
    """Hourly forecasts for the games' stadiums, in the same order. The service
    answers at once or not at all, so a slow one is asked again."""
    params = {
        "latitude": ",".join(str(g.place[0]) for g in games),
        "longitude": ",".join(str(g.place[1]) for g in games),
        "hourly": "precipitation,wind_gusts_10m",
        "models": "gfs_seamless",       # the US forecast the effect was measured on
        "wind_speed_unit": "mph", "timeformat": "unixtime",
        "past_days": 1, "forecast_days": 3,
    }
    try:
        answer = httpx.get(_URL, timeout=5.0, params=params)
    except httpx.TransportError:
        answer = httpx.get(_URL, timeout=5.0, params=params)
    answer.raise_for_status()
    return answer.json()


def parse(raw: Any, games: Sequence[OutdoorGame]) -> dict[str, GameWeather]:
    """Team -> the weather at its game, for games the forecast covers."""
    places = raw if isinstance(raw, list) else [raw]    # one place comes bare
    if len(places) != len(games):
        raise ValueError(f"asked for {len(games)} forecasts, got {len(places)}")
    found = {}
    for game, place in zip(games, places):
        hourly = place["hourly"]
        rain = dict(zip(hourly["time"], hourly["precipitation"]))
        gusts = dict(zip(hourly["time"], hourly["wind_gusts_10m"]))
        # Rounded to the hour. Each hour's rain is what fell in the hour before.
        start = int((game.kickoff + timedelta(minutes=30)).timestamp()) // _HOUR * _HOUR
        fell = [rain.get(start + _HOUR * n) for n in (1, 2, 3)]
        gust = gusts.get(start + _HOUR)
        if gust is None or None in fell:
            continue
        found.update(dict.fromkeys(game.teams, GameWeather(sum(fell), gust)))
    return found
