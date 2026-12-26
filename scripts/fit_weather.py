"""How much do rain and strong gusts cost, beyond what projections expect?

    uv run --with eccodes python scripts/fit_weather.py [first_season last_season]

Fits `_LOSS` in `engine/weather.py`. For each outdoor game it reads the
forecast issued six hours before kickoff from NOAA's archive of the HRRR
model, which Open-Meteo also uses for US games: rain over the three hours from
kickoff, and gusts an hour in. Players are compared with the average of their
Sleeper and ESPN projections, in half PPR, against everyone else that season.

The errors are clustered by game, because everyone in a game shares its
weather. Takes about two minutes, downloads a few GB and keeps none of it.
"""

from __future__ import annotations

import csv
import io
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import eccodes
import httpx
import numpy as np

from ffdo.engine.weather import GameWeather, points_kept
from ffdo.ingest import players
from ffdo.ingest.espn import weekly_projections as espn
from ffdo.ingest.weather import OutdoorGame, outdoor_games

HRRR = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
SLEEPER = "https://api.sleeper.app"
SCHEDULE = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
LEAD = 6
LEAST = {"QB": 10, "RB": 5, "WR": 5, "TE": 5, "K": 3}    # points projected
HALF_PPR = {"pass_yd": .04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2, "rush_yd": .1,
            "rush_td": 6, "rush_2pt": 2, "rec": .5, "rec_yd": .1, "rec_td": 6, "rec_2pt": 2,
            "fum_lost": -2}
TEAMS = {"OAK": "LV", "LA": "LAR"}
WIDTH = 1799    # of the HRRR grid


def _score(stats: dict) -> float:
    return sum(worth * (stats.get(key) or 0) for key, worth in HALF_PPR.items())


def _fields(http: httpx.Client, run: datetime, hour: int, wanted: list[str]) -> list[np.ndarray]:
    """Fields of one forecast hour, read by byte range from its index."""
    url = f"{HRRR}/hrrr.{run:%Y%m%d}/conus/hrrr.t{run:%H}z.wrfsfcf{hour:02d}.grib2"
    index = http.get(url + ".idx")
    index.raise_for_status()
    lines = [line.split(":", 3) for line in index.text.splitlines()]
    found = []
    for pattern in wanted:
        n = next(i for i, line in enumerate(lines) if re.match(pattern, line[3]))
        end = int(lines[n + 1][1]) - 1 if n + 1 < len(lines) else ""
        part = http.get(url, headers={"Range": f"bytes={lines[n][1]}-{end}"})
        message = eccodes.codes_new_from_message(part.content)
        found.append(eccodes.codes_get_values(message))
        eccodes.codes_release(message)
    return found


def _grid_index(http: httpx.Client, places: set[tuple[float, float]]) -> dict:
    url = f"{HRRR}/hrrr.20241201/conus/hrrr.t12z.wrfsfcf01.grib2"
    first, second = (int(line.split(":")[1])
                     for line in http.get(url + ".idx").text.splitlines()[:2])
    part = http.get(url, headers={"Range": f"bytes={first}-{second - 1}"})
    message = eccodes.codes_new_from_message(part.content)
    found = {p: eccodes.codes_grib_find_nearest(message, *p)[0]["index"] for p in places}
    eccodes.codes_release(message)
    return found


def _weather(http: httpx.Client, game: OutdoorGame, index: int) -> GameWeather | None:
    near = [index + x + y * WIDTH for x in range(-3, 4) for y in range(-3, 4)]
    kickoff = (game.kickoff + timedelta(minutes=30)).replace(minute=0)
    run = kickoff - timedelta(hours=LEAD)
    try:
        [before] = _fields(http, run, LEAD, [rf"APCP:surface:0-{LEAD} hour acc"])
        [after] = _fields(http, run, LEAD + 3, [rf"APCP:surface:0-{LEAD + 3} hour acc"])
        [gust] = _fields(http, run, LEAD + 1, ["GUST:surface"])
    except (httpx.HTTPError, StopIteration) as exc:
        print(f"  no forecast for {game.teams} {game.kickoff:%Y-%m-%d}: {exc!r}")
        return None
    return GameWeather(rain_mm=max(0.0, float((after - before)[near].mean())),
                       gust_mph=float(gust[near].mean()) * 2.237)


def _week(http: httpx.Client, feed: str, season: int, week: int) -> list[dict]:
    answer = http.get(f"{SLEEPER}/{feed}/nfl/{season}/{week}?season_type=regular"
                      + "".join(f"&position[]={p}" for p in LEAST))
    answer.raise_for_status()
    return answer.json()


def _fit(rows: list[tuple], columns: int) -> tuple[np.ndarray, np.ndarray]:
    """Least squares of (actual - projected) on projected x (effects, season),
    with errors clustered by game. `rows` are (game, season, projected, actual,
    effects)."""
    seasons = sorted({r[1] for r in rows})
    projected = np.array([r[2] for r in rows])
    x = np.array([[*r[4], *(r[1] == s for s in seasons)] for r in rows], float)
    x *= projected[:, None]
    y = np.array([r[3] for r in rows]) - projected
    inverse = np.linalg.inv(x.T @ x)
    fitted = inverse @ x.T @ y
    scores = defaultdict(lambda: np.zeros(x.shape[1]))
    for row, line in zip(rows, x * (y - x @ fitted)[:, None]):
        scores[row[0]] += line
    middle = sum(np.outer(s, s) for s in scores.values())
    return fitted[:columns], 1.96 * np.sqrt(np.diag(inverse @ middle @ inverse))[:columns]


def main() -> None:
    first, last = (int(a) for a in sys.argv[1:3]) if len(sys.argv) > 2 else (2018, 2026)
    seasons = range(first, last + 1)
    with httpx.Client(timeout=120, follow_redirects=True) as http, ThreadPoolExecutor(16) as pool:
        text = http.get(SCHEDULE).text
        played = [r for r in csv.DictReader(io.StringIO(text))
                  if int(r["season"]) in seasons and r["game_type"] == "REG" and r["home_score"]]
        weeks = sorted({(int(r["season"]), int(r["week"])) for r in played})
        finished = {r["game_id"] for r in played}
        opponent, roofless = {}, {}
        for r in played:
            for team in (r["home_team"], r["away_team"]):
                opponent[int(r["season"]), int(r["week"]), TEAMS.get(team, team)] = r["game_id"]
            roofless[r["game_id"]] = r["roof"] == "outdoors"
        games = {}
        for season, week in weeks:
            for game in outdoor_games(text, season, week):
                key = opponent.get((season, week, TEAMS.get(game.teams[0], game.teams[0])))
                if key in finished and game.place[0] > 24 and game.place[1] < -60:  # in the US
                    games[key] = game
        index = _grid_index(http, {g.place for g in games.values()})
        forecasts = dict(zip(games, pool.map(
            lambda g: _weather(http, g, index[g.place]), games.values())))
        projected = dict(zip(weeks, pool.map(lambda w: _week(http, "projections", *w), weeks)))
        actual = dict(zip(weeks, pool.map(lambda w: _week(http, "stats", *w), weeks)))
        everyone = http.get(f"{SLEEPER}/v1/players/nfl").json()
        profiles, ids = players.parse(everyone), players.espn_id_index(everyone)
        from_espn = {s: espn.parse(espn.fetch(s, deadline_seconds=120), s,
                                   espn_id_index=ids, profiles=profiles) for s in seasons}

    rows = defaultdict(list)
    for season, week in weeks:
        ours = {r["player_id"]: r.get("stats") or {} for r in projected[season, week]}
        theirs = from_espn[season].get(week, {})
        for r in actual[season, week]:
            pid, stats, position = r["player_id"], r.get("stats") or {}, r["player"]["position"]
            game = opponent.get((season, week, TEAMS.get(r.get("team"), r.get("team"))))
            if position not in LEAST or game is None or not (stats.get("gp") or 0) >= 1:
                continue
            if position == "K":
                expected, scored = [ours.get(pid, {}).get("pts_std") or 0], stats.get("pts_std") or 0
            else:
                expected = [_score(ours.get(pid, {})),
                            _score(theirs[pid].stats) if pid in theirs else 0]
                scored = _score(stats)
            expected = [e for e in expected if e > 0]
            weather = forecasts.get(game) if roofless[game] else GameWeather(0.0, 0.0)
            if not expected or weather is None or np.mean(expected) < LEAST[position]:
                continue
            # What the app's own curves call half or all of the effect.
            rain = (1 - points_kept("RB", GameWeather(weather.rain_mm, 0))) / (
                1 - points_kept("RB", GameWeather(99, 0)))
            gusts = (1 - points_kept("K", GameWeather(0, weather.gust_mph))) / (
                1 - points_kept("K", GameWeather(0, 99)))
            rows[position].append((game, season, np.mean(expected), scored, (rain, gusts)))
    print(f"{sum(f is not None for f in forecasts.values())} outdoor games")
    groups = {**{p: rows[p] for p in LEAST}, "QB, WR, TE": rows["QB"] + rows["WR"] + rows["TE"]}
    for name, group in groups.items():
        (rain, gusts), (rain_error, gust_error) = _fit(group, 2)
        print(f"{name:11} full rain {rain:+.1%} ± {rain_error:.1%}   "
              f"full gusts {gusts:+.1%} ± {gust_error:.1%}   ({len(group)} player games)")


if __name__ == "__main__":
    main()
