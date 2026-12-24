#!/usr/bin/env python
"""Tests the dynasty model on past seasons it hasn't seen: at the end of each
season from 2009 on, it learns from what was known then and forecasts the next
five. Compares it with the ageing table (which has seen all these seasons, so
the comparison flatters it) and with going by this season alone.

Usage: uv run python scripts/backtest_dynasty_model.py
"""

from __future__ import annotations

import sys

import numpy as np
from scipy.stats import spearmanr

from ffdo.domain.models import PlayerProfile
from ffdo.engine import dynasty_value
from ffdo.engine.dynasty_model import GAMES, DynastyModel
from ffdo.ingest import nfl_history

HALF_PPR = {"pass_yd": 0.04, "pass_td": 4, "pass_int": -2, "pass_2pt": 2, "rush_yd": 0.1,
            "rush_td": 6, "rush_2pt": 2, "rec": 0.5, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
            "st_td": 6, "fum_lost": -2}
FULL_PPR = {**HALF_PPR, "rec": 1.0, "bonus_rec_te": 1.0, "rush_fd": 0.5, "rec_fd": 0.5,
            "pass_int": -1, "fum": -1}
STARTERS = {"QB": 26, "RB": 38, "WR": 54, "TE": 16}  # in a 12-team superflex league
FIRST = 2009
TOP = 200


def table_value(points: float, position: str, age: float) -> float:
    """What the ageing table expects over the next five seasons, for a player
    at `points` times a replacement starter."""
    profile = PlayerProfile("p", "", "", position, None, int(age), None, None, True)
    outlook = dynasty_value.season_outlook(points * 100.0, profile)
    return dynasty_value.value(outlook, 100.0, season_left=0.0)


def run(name: str, scoring: dict[str, float]) -> None:
    history = nfl_history.seasons()
    last = int(history.season.max())
    truth = DynastyModel(history, scoring, STARTERS)
    rows = {key: i for i, key in enumerate(
        zip(history.player.tolist(), history.season.tolist(), strict=True))}
    result: dict[str, list[tuple[float, float]]] = {}
    for now in range(FIRST, last):
        model = DynastyModel(history, scoring, STARTERS, known_through=now)
        ahead = range(1, min(5, last - now) + 1)
        forecast, table, today, real = [], [], [], []
        for position in STARTERS:
            at = np.flatnonzero((history.season == now) & (history.position == position))
            inputs = model.inputs.take(at)
            level = truth._replacement[now, position]  # a number of points, to add positions up
            forecast += model.predict(position, inputs)[:, :len(ahead)].mean(1).tolist()
            table += [level * GAMES * table_value(p, position, a) / 100.0
                      for p, a in zip(inputs.points, inputs.age, strict=True)]
            today += ((inputs.points - 1) * level).tolist()
            real += [np.mean([truth._above[rows[pid, now + k]] if (pid, now + k) in rows else 0.0
                              for k in ahead]) for pid in history.player[at]]
        real = np.array(real)
        pool = np.zeros(len(real), bool)  # anybody's top 200
        for guess in (forecast, table, today):
            pool[np.argsort(-np.array(guess), kind="stable")[:TOP]] = True
        for label, guess in (("model", forecast), ("ageing table", table), ("this season", today)):
            guess = np.array(guess)
            result.setdefault(label, []).append((
                spearmanr(guess[pool], real[pool])[0],
                real[np.argsort(-guess, kind="stable")[:100]].mean()))
    print(f"\n{name}: seasons {FIRST} to {last - 1}")
    print(f"{'':14}rank agreement   its top 100 scored (points above replacement a season)")
    for label, scores in result.items():
        agree, scored = np.mean(scores, axis=0)
        wins = sum(m[0] > o[0] for m, o in zip(result["model"], scores, strict=True))
        print(f"{label:14}{agree:14.3f}{scored:18.1f}"
              + ("" if label == "model" else f"      model ahead in {wins} of {len(scores)}"))


if __name__ == "__main__":
    for title, weights in (("Full PPR", FULL_PPR), ("Half PPR", HALF_PPR)):
        if len(sys.argv) == 1 or sys.argv[1] in title.lower():
            run(title, weights)
