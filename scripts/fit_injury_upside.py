"""How often do questionable players sit, and who gets their points?

    uv run python scripts/fit_injury_upside.py [first_season last_season]

Fits the numbers in `engine/injury_upside.py`:

Sitting        Players on nflverse's injury reports who were projected for 6
               or more points in one of the three weeks before. Quarterbacks
               must have played 30 snaps the week before, or stand-ins who
               dress and never play count as sitting. "Sat" means Sleeper's
               stats have no game for them that week.
VACATED_SHARE  Players projected for 8 or more who played one week and missed
               the next: how much each teammate's projection rose, divided by
               the absent player's last projection. Teammates are ranked by
               the projection from before, among those who could play.

Points are half PPR. Downloads about 250 MB and keeps none of it.
"""

from __future__ import annotations

import csv
import io
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import httpx

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"
SLEEPER = "https://api.sleeper.app"
POSITIONS = ("QB", "RB", "WR", "TE")
WEEKS = range(1, 19)


def _table(http: httpx.Client, path: str) -> list[dict[str, str]]:
    answer = http.get(f"{NFLVERSE}/{path}")
    answer.raise_for_status()
    return list(csv.DictReader(io.StringIO(answer.text)))


def _week(http: httpx.Client, feed: str, season: int, week: int) -> dict[str, tuple]:
    """player -> (points, team, position, played, snaps)"""
    answer = http.get(f"{SLEEPER}/{feed}/nfl/{season}/{week}?season_type=regular"
                      + "".join(f"&position[]={p}" for p in POSITIONS))
    answer.raise_for_status()
    found = {}
    for row in answer.json():
        stats = row.get("stats") or {}
        position = (row.get("player") or {}).get("position")
        if position in POSITIONS:
            found[row["player_id"]] = (stats.get("pts_half_ppr") or 0.0, row.get("team"),
                                       position, (stats.get("gp") or 0) >= 1,
                                       stats.get("off_snp") or 0)
    return found


def main() -> None:
    first, last = (int(a) for a in sys.argv[1:3]) if len(sys.argv) > 2 else (2022, 2025)
    seasons = range(first, last + 1)
    with httpx.Client(timeout=90, follow_redirects=True) as http, ThreadPoolExecutor(6) as pool:
        keys = [(s, w) for s in seasons for w in WEEKS]
        projected = dict(zip(keys, pool.map(lambda k: _week(http, "projections", *k), keys)))
        actual = dict(zip(keys, pool.map(lambda k: _week(http, "stats", *k), keys)))
        reports = list(pool.map(lambda s: _table(http, f"injuries/injuries_{s}.csv"), seasons))
        rosters = list(pool.map(
            lambda s: _table(http, f"weekly_rosters/roster_weekly_{s}.csv"), seasons))
    sleeper_id = {r["gsis_id"]: r["sleeper_id"].split(".")[0]
                  for table in rosters for r in table if r["gsis_id"] and r["sleeper_id"]}

    def played(season: int, week: int, pid: str) -> bool:
        return pid in actual[season, week] and actual[season, week][pid][3]

    sat = defaultdict(list)
    for season, table in zip(seasons, reports):
        for r in table:
            week, pid = int(r["week"]), sleeper_id.get(r["gsis_id"])
            if (r["game_type"] != "REG" or r["position"] not in POSITIONS or pid is None
                    or week not in WEEKS):
                continue
            recent = [projected[season, w][pid][0] for w in range(max(1, week - 3), week)
                      if pid in projected[season, w]]
            if max(recent, default=0) < 6:
                continue
            group = "QB" if r["position"] == "QB" else "other"
            missed = not played(season, week, pid)
            before = actual.get((season, week - 1), {}).get(pid)
            if before is not None and before[3]:
                sat["any status, played the week before", group, ""].append(missed)
            if group == "QB" and (before is None or before[4] < 30):
                continue
            if r["report_status"] in ("Questionable", "Doubtful"):
                sat[r["report_status"], group, "all"].append(missed)
                sat[r["report_status"], group, r["practice_status"].strip()].append(missed)
    print("Sitting")
    for key, misses in sorted(sat.items()):
        print(f"  {' / '.join(key):75} {sum(misses) / len(misses):.2f}  ({len(misses)})")

    rises = defaultdict(list)
    for season in seasons:
        for week in range(2, 19):
            before, after = projected[season, week - 1], projected[season, week]
            teams_playing = {row[1] for row in actual[season, week].values() if row[3]}
            for pid, (points, team, position, _) in before.items():
                if (points < 8 or team not in teams_playing or played(season, week, pid)
                        or not played(season, week - 1, pid)):
                    continue
                mates = sorted(
                    ((row[0], mate) for mate, row in before.items()
                     if mate != pid and row[1:3] == (team, position)
                     and (after.get(mate, (0,))[0] or played(season, week, mate))),
                    reverse=True)
                for rank, (was, mate) in enumerate(mates[:4], start=1):
                    rises[position, rank].append((after.get(mate, (0,))[0] - was, points))
    print("VACATED_SHARE")
    for key, seen in sorted(rises.items()):
        share = sum(rise * points for rise, points in seen) / sum(p * p for _, p in seen)
        print(f"  {key[0]} teammate {key[1]}  {share:.2f}  ({len(seen)} absences)")


if __name__ == "__main__":
    main()
