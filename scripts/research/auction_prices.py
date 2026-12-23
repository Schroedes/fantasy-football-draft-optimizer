"""What does the P-Vegas room pay, and how well do the app's prices predict it?

    python scripts/research/auction_prices.py
Leave-one-year-out: every year's curve is learned from the other years only (forward-only for 2026).
2025 was superflex: its QB prices are dropped, and its other prices are rescaled so non-QB money matches a one-QB year.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data import OFF, RES
from leagues import ME, draft, league
from snake import engine_vor, replacement
from tables import CFG, build

YEARS = list(range(2021, 2027))


def sales():
    out = []
    for y in YEARS:
        _, d = draft("pvegas", y)
        t = build("pvegas", y)["df"]
        d = d[d.pos.isin(OFF)].copy()
        d["y"] = y
        d["adp"] = d.pid.map(t.adp)
        d["half"] = d.pid.map(t.adp_half)
        d["proj"] = d.pid.map(t.proj)
        d["ecr"] = d.pid.map(t.ecr)
        out.append(d)
    s = pd.concat(out)
    s["adp"] = s.adp.fillna(260.0).clip(upper=260)
    # superflex year: put its non-QB dollars back on a one-QB scale
    s["price"] = s.amount.astype(float)
    nonqb = s[s.pos != "QB"].groupby("y").amount.sum()
    f = nonqb.drop(2025).mean() / nonqb[2025]
    m = (s.y == 2025) & (s.pos != "QB")
    s.loc[m, "price"] = 1 + (s.price[m] - 1) * f
    s["use"] = ~((s.y == 2025) & (s.pos == "QB"))
    return s


def fit_curve(s):
    """price = 1 + exp(a + b*log(adp+4) + c*(adp/100) + position offsets [early, late]); weighted least squares on log(price-1 + .5)."""
    X = design(s.adp.to_numpy(), s.pos.to_numpy())
    y = np.log(s.price.to_numpy() - 1 + .5)
    beta = np.linalg.solve(X.T @ X + 1e-3 * np.eye(X.shape[1]), X.T @ y)
    raw = np.exp(X @ beta) - .5
    k = (s.price - 1).sum() / np.clip(raw, 0, None).sum()  # undo the bias from fitting in logs
    return beta, k


def design(adp, pos):
    l = np.log(adp + 4)
    cols = [np.ones(len(adp)), l, l ** 2, l ** 3]
    for p in ("QB", "RB", "TE"):
        m = (pos == p).astype(float)
        cols += [m, m * l]
    return np.stack(cols, 1)


def predict(model, adp, pos):
    beta, k = model
    return 1 + np.clip(np.exp(design(np.clip(adp, 1, 260), pos) @ beta) - .5, 0, None) * k


def app_prices(y):
    """The shipped engine's baseline dollars for that year's board."""
    t = build("pvegas", y)
    c = CFG["pvegas"]
    v = engine_vor(t["df"].proj.to_numpy(), t, c)
    slots = c.teams * c.rounds
    s = np.clip(v, 0, None)
    per = (c.teams * 200 - slots) / np.sort(s)[::-1][:slots].sum()
    return pd.Series(1 + s * per, index=t["df"].index)


if __name__ == "__main__":
    s = sales()
    rows, allp = [], []
    for y in YEARS:
        tr = s[(s.y != y) & s.use] if y != 2026 else s[(s.y < 2026) & s.use]
        te = s[(s.y == y) & s.use].copy()
        te["room"] = predict(fit_curve(tr), te.adp.to_numpy(), te.pos.to_numpy())
        te["app"] = te.pid.map(app_prices(y)).fillna(1.0)
        allp.append(te)
        big = te.price >= 5
        rows.append({"year": y, "n": len(te), "app MAE": (te.app - te.price).abs().mean(), "room MAE": (te.room - te.price).abs().mean(),
                     "app MAE $5+": (te.app - te.price)[big].abs().mean(), "room MAE $5+": (te.room - te.price)[big].abs().mean(),
                     "app corr": te.app.corr(te.price), "room corr": te.room.corr(te.price)})
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    a = pd.concat(allp)
    a["tier"] = pd.cut(a.price, [0, 1, 5, 15, 30, 45, 100], labels=["$1", "2-5", "6-15", "16-30", "31-45", "46+"])
    print("\nmean actual / room curve / app price by position (players sold):")
    print(a.groupby("pos")[["price", "room", "app"]].sum().div(6).round(0).to_string())
    a["pt"] = pd.cut(a.room, [0, 2, 6, 15, 30, 45, 100])
    g = a.groupby("pt", observed=True)
    print("\nby predicted room price: actual mean, spread (p10-p90) and app price")
    print(pd.DataFrame({"n": g.size(), "actual": g.price.mean(), "p10": g.price.quantile(.1), "p90": g.price.quantile(.9), "sd": g.apply(lambda x: (x.price - x.room).std()), "app": g.app.mean()}).round(1).to_string())
    print("\nshare of budget by team rank of spend: top-1/2/3 player share per team, by year; and result (my rows)")
    top = s.sort_values("amount", ascending=False).groupby(["y", "rid"]).amount.apply(lambda x: x.head(2).sum()).unstack(0)
    print("top-2 spend: mean by year", top.mean().round(0).to_dict(), "| mine", top.loc[ME["pvegas"]].to_dict())
    s.to_csv(RES / "pvegas_sales.csv", index=False)
