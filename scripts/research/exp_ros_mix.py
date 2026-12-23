"""Is the ML model useful as a second opinion? Averages it with the simple formula. Run exp_ros.py first."""
import numpy as np
import pandas as pd

import exp_ros as x
from data import CACHE

MIX, MIX0, MIXF, MIXN = "simple + ML with nflverse", "simple + ML without nflverse", "simple + ML scrambled (placebo)", "simple + this week's projection"

if __name__ == "__main__":
    P = pd.read_parquet(CACHE / "ros_preds.parquet")
    for n, m in ((MIX, x.ML4W), (MIX0, x.ML0), (MIXF, x.FAKE), (MIXN, x.NOW)):
        P[n] = (P[x.BASE] + P[m]) / 2
    x.METHODS = [x.APP, x.BASE, x.LIN, x.ML4W, MIX, MIX0, MIXF, MIXN]
    x.PRED = P
    pd.set_option("display.width", 250)
    rel = P[P[["app", "prj"]].max(axis=1) > 4]
    x.summary(rel.groupby(["season", "week", "pos"]).apply(lambda g: pd.Series({m: g[m].corr(g.fut, method="spearman") for m in x.METHODS}), include_groups=False).groupby("season").mean(), x.BASE, "rank correlation", 3)
    a = pd.concat(map(x.pickups, x.REDRAFT)).groupby(["season", "m"])[["n", "fut", "n_real", "matched"]].sum()
    x.summary((a.fut / a.n).unstack()[x.METHODS], x.BASE, "best real free agents, points per week")
    x.summary((a.matched / a.n_real).unstack()[x.METHODS], x.BASE, "same number of adds as managers made")
    g = x.swaps(P, x.APP).groupby(["season", "m"]).gain.mean().unstack()
    x.summary(g, x.BASE, "trade pairs the app values equally: points per week gained")
    e = g[MIX] - g[MIXF]
    print(f"\ntrade gain, nflverse mix minus scrambled mix: {e.mean():+.2f} (se {e.std() / np.sqrt(len(e)):.2f}), ahead {(e > 0).sum()}/6")
