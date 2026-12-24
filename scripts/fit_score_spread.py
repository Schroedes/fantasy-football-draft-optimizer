"""How far do players' weekly scores land from what was expected of them?

    uv run --with pandas --with pyarrow python scripts/fit_score_spread.py [first_season last_season]

Fits `engine.chopped.SCORE_SPREAD` from nflverse's public weekly stats. The
projections used in the research aren't kept in git, so the expectation here
is the player's own average over his earlier games that season (four or more),
pulled a little towards his position's. That is a worse guess than a real
projection, so the spread comes out slightly wide, never too narrow.

Also prints the same spread for whole lineups, as a check that adding up
players' variances isn't far off despite teammates' scores being related.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

URL = ("https://github.com/nflverse/nflverse-data/releases/download/"
       "stats_player/stats_player_week_{}.parquet")
LINEUP = {"QB": 1, "RB": 2, "WR": 3, "TE": 1}


def load(season: int) -> pd.DataFrame:
    d = pd.read_parquet(URL.format(season))
    d = d[(d.season_type == "REG") & d.position.isin(LINEUP)].copy()
    d["pts"] = (d.fantasy_points + d.fantasy_points_ppr) / 2   # half PPR
    d = d.sort_values(["player_id", "week"])
    before = d.groupby("player_id").pts
    d["n"] = before.cumcount()
    d["mean"] = before.transform(lambda s: s.shift().expanding().mean())
    d = d[d.n >= 4]
    typical = d.groupby("position")["mean"].transform("mean")
    d["expected"] = (d["mean"] * d.n + typical * 2) / (d.n + 2)
    return d[["season", "week", "player_id", "position", "expected", "pts"]]


def main() -> None:
    first, last = (int(a) for a in sys.argv[1:3]) if len(sys.argv) > 2 else (2021, 2025)
    d = pd.concat([load(y) for y in range(first, last + 1)], ignore_index=True)
    d = d[d.expected > 4]
    d["miss"] = d.pts - d.expected
    print(f"{len(d)} player-weeks, {first}-{last}, half PPR")
    for pos, g in d.groupby("position"):
        # Squared misses against squared expectation would let a few huge
        # games set the slope; the mean absolute miss doesn't.
        slope, base = np.polyfit(g.expected, g.miss.abs() * 1.2533, 1)
        print(f"  {pos}: {base:.1f} + {slope:.2f} x projection   (bias {g.miss.mean():+.2f}, n={len(g)})")

    rng, real, added = np.random.default_rng(0), [], []
    fit = {p: np.polyfit(g.expected, g.miss.abs() * 1.2533, 1) for p, g in d.groupby("position")}
    d["var"] = [np.polyval(fit[p], e) ** 2 for p, e in zip(d.position, d.expected)]
    for _, wk in d.groupby(["season", "week"]):
        # Deal the week's better players into random lineups.
        pools = {p: wk[wk.position == p].nlargest(12 * n, "expected") for p, n in LINEUP.items()}
        if any(len(pools[p]) < 12 * n for p, n in LINEUP.items()):
            continue
        for _ in range(20):
            picks = [g.iloc[rng.permutation(len(g))] for g in pools.values()]
            for t in range(12):
                team = pd.concat([g.iloc[t * n:(t + 1) * n] for g, n in zip(picks, LINEUP.values())])
                real.append(team.miss.sum())
                added.append(team["var"].sum())
    print(f"lineups of 7: real spread {np.std(real):.1f}, from adding up players {np.sqrt(np.mean(added)):.1f}")


if __name__ == "__main__":
    main()
