"""Which preseason number best predicts season points? Weeks 1-17 totals, unplayed players kept as zeros.

    python scripts/research/projections_eval.py
Tune = 2018-2022, holdout = 2024-2025 (2023 reported separately: ESPN's file for it is damaged).
"""
import numpy as np
import pandas as pd

from data import OFF, asof_ecr
from tables import DRAFT_DATE, build


def frame(key="boomers", top=200):
    out = []
    for y in range(2018, 2026):
        t = build(key, y)
        d = t["df"].copy()
        d["y"], d["act"] = y, t["act"].sum(1)
        d = d[(d.adp <= top) | (d.proj.rank(ascending=False) <= top)]
        out.append(d)
    return pd.concat(out).reset_index(names="pid")


def metrics(d, col):
    """Mean within-season, within-position rank correlation, and MAE after matching each position's scale on the tune years."""
    rho, n = [], []
    for _, g in d.groupby(["y", "pos"]):
        if len(g) > 8:
            rho.append(g[col].rank().corr(g.act.rank()))
            n.append(len(g))
    return np.average(rho, weights=n)


if __name__ == "__main__":
    d = frame()
    d["ecr_pts"] = d.ecr_pts.where(d.ecr_pts.notna(), np.nan)
    # put the projection on the same expected-points scale as the market curves (healthy projections run high)
    tune = d[d.y <= 2022]
    for p in OFF:
        b, a = np.polyfit(tune[tune.pos == p].proj, tune[tune.pos == p].act, 1)
        d.loc[d.pos == p, "proj_c"] = a + b * d.proj
        print(p, "actual = %.0f + %.2f x projection (tune years)" % (a, b))
    d["avg_pa"] = (d.proj_c + d.adp_pts) / 2
    d["avg_pe"] = (d.proj_c + d.ecr_pts) / 2
    d["avg3"] = (d.proj_c + d.ecr_pts + d.adp_pts) / 3
    d["avg_ae"] = (d.adp_pts + d.ecr_pts) / 2
    cols = ["adp_pts", "ecr_pts", "proj_c", "avg_pa", "avg_pe", "avg_ae", "avg3"]
    rows = {}
    for c in cols:
        rows[c] = {f"rho {y}": metrics(d[(d.y == y)], c) if d[d.y == y][c].notna().any() else np.nan for y in range(2018, 2026)}
        for nm, g in (("tune", d[d.y.isin([2020, 2021, 2022])]), ("hold", d[d.y.isin([2024, 2025])])):
            rows[c]["mae " + nm] = (g[c] - g.act).abs().mean()
            rows[c]["rho " + nm] = metrics(g, c)
    print(pd.DataFrame(rows).T.round(3).to_string())
    # weights: OLS of actual on the three signals, tune seasons with all three
    for lab, g in (("tune 20-22", d[d.y.isin([2020, 2021, 2022])]), ("hold 24-25", d[d.y.isin([2024, 2025])])):
        X = g[["proj_c", "adp_pts", "ecr_pts"]].to_numpy()
        w, *_ = np.linalg.lstsq(np.c_[X, np.ones(len(X))], g.act, rcond=None)
        print(lab, "OLS weights proj/adp/ecr/const", w.round(2), "n", len(g))
    # does the disagreement between projection and market carry signal?
    for y, g in d.groupby("y"):
        r = np.corrcoef(g.proj_c - g.adp_pts, g.act - g.adp_pts)[0, 1]
        e = np.corrcoef((g.ecr_pts - g.adp_pts).fillna(0), g.act - g.adp_pts)[0, 1] if g.ecr_pts.notna().any() else np.nan
        print(y, "corr(proj-adp, actual-adp) %.3f | corr(ecr-adp, actual-adp) %.3f | n %d" % (r, e, len(g)))
