#!/usr/bin/env python
"""Builds the two files the dynasty model learns from, out of nflverse's
public data (CC BY 4.0, https://github.com/nflverse/nflverse-data):

  src/ffdo/data/nfl_seasons.csv.gz  every QB, RB, WR and TE season since 1999
  src/ffdo/data/nfl_players.csv.gz  draft pick and birth date by Sleeper id

Run it twice a year and commit the result: after the NFL draft, so that the
new rookies have a draft pick, and after the regular season, so that the model
learns from it. Then run scripts/backtest_dynasty_model.py.

Usage: uv run python scripts/build_nfl_history.py <last finished season>
"""

from __future__ import annotations

import csv
import gzip
import io
import re
import sys
from datetime import date
from pathlib import Path

import httpx

from ffdo.ingest.client import V1, SleeperClient

RELEASES = "https://github.com/nflverse/nflverse-data/releases/download"
OUT = Path(__file__).resolve().parents[1] / "src" / "ffdo" / "data"
FIRST_SEASON = 1999
POSITIONS = {"QB": "QB", "RB": "RB", "FB": "RB", "HB": "RB", "WR": "WR", "TE": "TE"}
# nflverse's name for each stat -> Sleeper's, which league settings use.
STATS = {
    "attempts": "pass_att", "completions": "pass_cmp", "passing_yards": "pass_yd",
    "passing_tds": "pass_td", "passing_interceptions": "pass_int",
    "sacks_suffered": "pass_sack", "passing_first_downs": "pass_fd",
    "passing_2pt_conversions": "pass_2pt",
    "carries": "rush_att", "rushing_yards": "rush_yd", "rushing_tds": "rush_td",
    "rushing_first_downs": "rush_fd", "rushing_2pt_conversions": "rush_2pt",
    "receptions": "rec", "receiving_yards": "rec_yd", "receiving_tds": "rec_td",
    "receiving_first_downs": "rec_fd", "receiving_2pt_conversions": "rec_2pt",
    "special_teams_tds": "st_td", "fumbles_total": "fum", "fumbles_lost_total": "fum_lost",
}


def fetch(client: httpx.Client, path: str) -> list[dict[str, str]]:
    response = client.get(f"{RELEASES}/{path}")
    response.raise_for_status()
    return list(csv.DictReader(io.StringIO(response.text)))


def whole(value: str) -> int:
    return round(float(value)) if value not in ("", "NA") else 0


def name_key(name: str) -> str:
    letters = re.sub(r"[^a-z ]", "", name.lower().replace("-", " "))
    return re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", letters).replace(" ", "")


def sleeper_ids(players: dict[str, dict[str, str]]) -> dict[str, str]:
    """{nflverse id: Sleeper id}. By shared id where Sleeper has one, else by
    name and birth date, or by name and first season: the two sometimes disagree
    on a birthday."""
    by_espn = {str(whole(p["espn_id"])): pid for pid, p in players.items() if whole(p["espn_id"])}
    by_name = {(name_key(p["display_name"]), p["birth_date"]): pid for pid, p in players.items()}
    by_debut: dict[tuple[str, str], list[str]] = {}
    for pid, p in players.items():
        if p["position"] in POSITIONS:
            by_debut.setdefault((name_key(p["display_name"]), p["rookie_season"]), []).append(pid)
    client = SleeperClient()
    try:
        feed = client.get_json(f"{V1}/players/nfl")
    finally:
        client.close()
    found: dict[str, str] = {}
    for sleeper_id, p in feed.items():
        if p.get("position") not in POSITIONS:
            continue
        name = name_key(p.get("full_name") or "")
        debut = by_debut.get((name, str((p.get("metadata") or {}).get("rookie_year"))), [])
        gsis = (p.get("gsis_id") or "").strip()
        pid = (gsis if gsis in players else by_espn.get(str(p.get("espn_id")))
               or by_name.get((name, p.get("birth_date")))
               or (debut[0] if len(debut) == 1 else None))
        if pid:
            found.setdefault(pid, sleeper_id)
    return found


def write(name: str, header: list[str], rows: list[list]) -> None:
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    OUT.mkdir(exist_ok=True)
    # No timestamp, so that unchanged data gives an unchanged file.
    (OUT / name).write_bytes(gzip.compress(text.getvalue().encode(), mtime=0))
    print(f"{name}: {len(rows)} rows")


def main() -> None:
    last = int(sys.argv[1])
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        players = {p["gsis_id"]: p for p in fetch(client, "players/players.csv") if p["gsis_id"]}
        lines = {}
        for season in range(FIRST_SEASON, last + 1):
            for row in fetch(client, f"stats_player/stats_player_reg_{season}.csv"):
                if row["position"] in POSITIONS and row["player_id"] in players:
                    lines[row["player_id"], season] = row

    # A player keeps an empty line for two seasons after he was drafted or last
    # played. That is all anyone could know then: lines only for those who came
    # back would tell the model who does.
    empty = set()
    position = {pid: POSITIONS[row["position"]] for (pid, _), row in lines.items()}
    for pid, season in lines:
        empty |= {(pid, season + 1), (pid, season + 2)}
    for pid, p in players.items():
        year = whole(p["draft_year"])
        if p["position"] in POSITIONS and whole(p["draft_pick"]) and year >= FIRST_SEASON:
            position.setdefault(pid, POSITIONS[p["position"]])
            empty |= {(pid, year), (pid, year + 1)}

    ids = sleeper_ids(players)
    seasons = []
    for pid, season in sorted(set(lines) | {k for k in empty if k[1] <= last}):
        p = players[pid]
        if not p["birth_date"] or p["birth_date"] == "NA":
            continue
        row = lines.get((pid, season))
        stats = [whole(row[name]) for name in STATS] if row else [0] * len(STATS)
        age = (date(season, 12, 31) - date.fromisoformat(p["birth_date"])).days / 365.25
        seasons.append([
            ids.get(pid, pid), season, position[pid], round(age, 1),
            max(0, season - (whole(p["rookie_season"]) or season)), whole(p["draft_pick"]),
            whole(row["games"]) if row else 0, *stats])
    write("nfl_seasons.csv.gz",
          ["player", "season", "position", "age", "years", "pick", "games", *STATS.values()], seasons)
    write("nfl_players.csv.gz", ["player", "pick", "birth_date"], sorted(
        [sleeper_id, whole(players[pid]["draft_pick"]), players[pid]["birth_date"]]
        for pid, sleeper_id in ids.items() if whole(players[pid]["last_season"]) >= last - 1))


if __name__ == "__main__":
    main()
