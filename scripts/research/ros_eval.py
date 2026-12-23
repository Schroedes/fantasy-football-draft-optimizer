"""Rest-of-season value: the app blends preseason with points per week so far; the alternative blends preseason with the
latest weekly projections. Which better predicts the points still to come?   python scripts/research/ros_eval.py"""
import numpy as np
import pandas as pd

import sim
from snake import build

K = 4


def app_level(t):
    """The app's pace blend, per week: preseason and points per week so far weigh the same after four weeks. [player, w] uses weeks < w."""
    pre = t["df"].proj.to_numpy() / 17
    out = np.zeros_like(t["act"])
    for w in range(17):
        k = K / (K + w)
        out[:, w] = k * pre + (1 - k) * (t["act"][:, :w].sum(1) / w if w else 0)
    return out


if __name__ == "__main__":
    rows = []
    for key in ("boomers", "espn"):
        for y in range(2018, 2026):
            t = build(key, y)
            pre = t["df"].adp_pts.to_numpy() / 16
            A, P, S = app_level(t), sim.ros_level(t["wp"], pre), t["wp"]
            for w in range(2, 13):  # deciding before week w+1
                fut = t["act"][:, w:].sum(1) / (17 - w)
                rel = (np.maximum.reduce([A[:, w], P[:, w]]) > 4) & (S[:, w] > 0)  # healthy and playing this week, so injury news is not the difference
                for q in range(4):
                    m = rel & (t["pos"] == q)
                    r = {"key": key, "y": y, "w": w, "q": q, "n": m.sum()}
                    for nm, X in (("app: preseason + pace", A[:, w]), ("preseason + projections", P[:, w]), ("next week's projection only", S[:, w]), ("half and half", .5 * A[:, w] + .5 * P[:, w])):
                        r[nm] = pd.Series(X[m]).corr(pd.Series(fut[m]), method="spearman")
                    # waiver-type decision: best 'free agent' = the best of players outside the preseason top ranks, by each method
                    fa = m & (t["df"].adp.to_numpy() > 130)
                    if fa.sum() > 8:
                        for nm, X in (("app", A[:, w]), ("projections", P[:, w]), ("half", .5 * A[:, w] + .5 * P[:, w])):
                            top = np.argsort(-np.where(fa, X, -9))[:5]
                            r["pickup " + nm] = fut[top].mean()
                    rows.append(r)
    d = pd.DataFrame(rows)
    c = [x for x in d if x not in ("key", "y", "w", "q", "n")]
    a = d.groupby("y")[c].mean()
    pd.set_option("display.width", 250)
    print(a.round(3).T.to_string())
    b = d.groupby(["y"])[c].mean()
    for x, z in (("preseason + projections", "app: preseason + pace"), ("half and half", "app: preseason + pace"), ("pickup projections", "pickup app"), ("pickup half", "pickup app")):
        e = b[x] - b[z]
        print(f"{x} minus {z}: {e.mean():+.3f} (se {e.std() / np.sqrt(len(e)):.3f}), better in {(e > 0).sum()}/8 seasons; 2023-25 {e.loc[2023:].mean():+.3f}")
