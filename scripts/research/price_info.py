"""When the P-Vegas room pays less (or more) than its usual curve for a player, is it noise or knowledge?
Regress real season points on [curve price, paid minus curve]. If the second slope is as big as the first, prices are fully
informed and 'bargains' are an illusion; if it is zero, every deviation is a real bargain."""
import numpy as np
import pandas as pd

from auction_prices import fit_curve, predict, sales
from tables import build

s = sales()
s = s[s.use].copy()
parts = []
for y, g in s.groupby("y"):
    g = g.copy()
    g["room"] = predict(fit_curve(s[s.y != y]), g.adp.to_numpy(), g.pos.to_numpy())
    t = build("pvegas", y)
    wk = 15 if y == 2026 else 17
    act = pd.Series(t["act"][:, :wk].sum(1) * 17 / wk, index=t["df"].index)
    g["act"], g["projc"] = g.pid.map(act).fillna(0.0), g.proj.fillna(0) * .83
    parts.append(g)
d = pd.concat(parts)
d["dev"] = d.price - d.room


def fit(x, cols):
    X = np.column_stack([x[c] for c in cols] + [(x.pos == p).astype(float) for p in ("QB", "RB", "WR", "TE")])
    b, *_ = np.linalg.lstsq(X, x.act, rcond=None)
    # season-clustered bootstrap
    ys, bs, rng = x.y.unique(), [], np.random.default_rng(0)
    for _ in range(400):
        z = pd.concat([x[x.y == q] for q in rng.choice(ys, len(ys))])
        Z = np.column_stack([z[c] for c in cols] + [(z.pos == p).astype(float) for p in ("QB", "RB", "WR", "TE")])
        bs.append(np.linalg.lstsq(Z, z.act, rcond=None)[0][:len(cols)])
    return b[:len(cols)], np.std(bs, 0)


for lab, x in (("all sales $5+ on curve", d[d.room >= 5]), ("$15+", d[d.room >= 15])):
    b, se = fit(x, ["room", "dev"])
    print(f"{lab:24s} n={len(x)}: points per curve $ {b[0]:.2f} (se {se[0]:.2f}); points per $ paid above curve {b[1]:.2f} (se {se[1]:.2f}) -> share of deviation that is knowledge {b[1] / b[0]:.0%}")
    b, se = fit(x, ["room", "dev", "projc"])
    print(f"{'':24s}   adding my projection: curve {b[0]:.2f}, deviation {b[1]:.2f} (se {se[1]:.2f}), projection {b[2]:.2f} (se {se[2]:.2f})")
