#!/usr/bin/env python
"""Fits DYNASTY_POINTS_KEPT: the share of his points a player keeps from one
season to the next, by position and age. Prints it for a human to review and
paste into domain/constants.py.

Players are picked by the season before the one they are measured from, and
one who is gone later counts as zero. Without the first, everybody looks like
he is about to decline; without the second, nobody ever retires.

Usage: uv run python scripts/fit_dynasty_ageing.py [last-season]
"""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date

import numpy as np
from scipy.optimize import minimize

from ffdo.domain.constants import STANDARD_HALF_PPR
from ffdo.engine.scoring import score_stats
from ffdo.ingest.client import V1, SleeperClient

FIRST_SEASON = 2013  # earlier ones miss players who have since retired
STARTERS = {"QB": 26, "RB": 38, "WR": 54, "TE": 16}  # in a 12-team superflex league
WEIGHTS = {**STANDARD_HALF_PPR, "rec": 1.0}
AGES = range(20, 43)
AHEAD = 5
MAX_GROWTH = 0.12


def kept(params, age, years):
    """Share of his points kept after `years` more seasons. Each season is
    exp(growth - decline), and decline grows with age."""
    growth, level, slope = params
    total = np.zeros_like(age, dtype=float)
    for year in range(AHEAD):
        step = min(growth, MAX_GROWTH) - np.exp(level + slope * (age + year - 27))
        total += np.where(year < years, step, 0.0)
    return np.exp(total)


def load(last: int):
    """{(player, season): points over a full season}, {(season, position): his
    starters' line}, {player: (position, birth date)}."""
    client = SleeperClient()
    try:
        players = {
            pid: ("RB" if p["position"] == "FB" else p["position"], date.fromisoformat(p["birth_date"]))
            for pid, p in client.get_json(f"{V1}/players/nfl").items()
            if p.get("position") in (*STARTERS, "FB") and p.get("birth_date")}
        raw = {season: client.get_json(f"{V1}/stats/nfl/regular/{season}")
               for season in range(FIRST_SEASON, last + 1)}
    finally:
        client.close()
    points, line = {}, {}
    for season, stats in raw.items():
        by_position = defaultdict(list)
        weeks = max((s.get("gp") or 0) for s in stats.values() if s)
        for pid, s in stats.items():
            if pid in players and s and s.get("gp"):
                points[pid, season] = score_stats(s, WEIGHTS) * 17 / weeks
                by_position[players[pid][0]].append(points[pid, season])
        for position, starters in STARTERS.items():
            line[season, position] = sorted(by_position[position], reverse=True)[starters - 1]
    return points, line, players


def fit(points, line, players, last: int) -> dict[str, np.ndarray]:
    groups = defaultdict(lambda: [0.0, 0.0, 0.0, 0])  # points now, points later, sum of ages, players
    for (pid, before), pts in points.items():
        position, born = players[pid]
        now = before + 1
        if pts < 0.6 * line[before, position]:
            continue
        age = (date(now, 9, 5) - born).days / 365.25
        for years in range(1, AHEAD + 1):
            if now + years <= last:
                g = groups[position, min(max(int(age), 21), 38), years]
                g[0] += points.get((pid, now), 0.0)
                g[1] += points.get((pid, now + years), 0.0)
                g[2] += age
                g[3] += 1
    out = {}
    for position in STARTERS:
        rows = [(years, *g) for (pos, _age, years), g in groups.items() if pos == position]
        years, before, after, ages, n = (np.array(column, dtype=float) for column in zip(*rows))

        def loss(params):
            miss = after - before * kept(params, ages / n, years)
            return float((miss ** 2 / (before + 50)).sum())

        starts = ((0.05, -2.0, 0.15), (0.1, -1.5, 0.1), (0.0, -3.0, 0.3))
        out[position] = min((minimize(loss, s, method="Nelder-Mead", options={"maxiter": 4000})
                             for s in starts), key=lambda r: r.fun).x
    return out


def main() -> None:
    last = int(sys.argv[1]) if len(sys.argv) > 1 else date.today().year - 1
    params = fit(*load(last), last)
    print(f"# Fit from Sleeper season stats, {FIRST_SEASON} to {last}")
    print("DYNASTY_POINTS_KEPT: Final[dict[str, dict[int, float]]] = {")
    for position, p in params.items():
        print(f'    "{position}": {{')
        shares = [f"{age}: {kept(p, np.array(age + 0.5), 1):.2f}" for age in AGES]
        for i in range(0, len(shares), 8):
            print("        " + ", ".join(shares[i:i + 8]) + ",")
        print("    },")
    print("}")


if __name__ == "__main__":
    main()
