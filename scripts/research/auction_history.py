"""Reality check for the auction simulator: in the six real P-Vegas auctions (72 team-seasons), did the way money was spread
relate to results, and does the simulated relationship look the same? Outcome = points from the drafted roster alone, started by
projection, no waivers (isolates the draft)."""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from data import OFF
from diagnose import ladder
from leagues import ME, draft
from tables import build


def one(y):
    from auction import room_price
    lg, reg, d = ladder("pvegas", y)
    _, pk = draft("pvegas", y)
    t = build("pvegas", y)
    rp = pd.Series(room_price(t), index=t["df"].index)
    vals = pk.assign(room=pk.pid.map(rp).fillna(1.0))
    rows = []
    for rid, g in vals.groupby("rid"):
        a = g.amount.sort_values(ascending=False).to_numpy()
        nst = len(lg.starters)
        rows.append({"y": y, "rid": rid, "top1": a[0], "top2": a[:2].sum(), "top3": a[:3].sum(), "bench$": a[nst:].sum(), "bargain": (g.room - g.amount).sum() if y != 2025 else np.nan,
                     "draft_pts": d.A[rid], "pf": d.PF[rid], "waiver": d.C[rid] - d.B[rid], "weeks": reg.week.nunique()})
    x = pd.DataFrame(rows)
    x["z"] = (x.draft_pts - x.draft_pts.mean()) / x.weeks
    x["wz"] = x.waiver / x.weeks
    return x


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as ex:
        x = pd.concat(ex.map(one, range(2021, 2027)))
    print("per-year spread of draft points/week, sd:", x.groupby("y").z.std().round(1).to_dict())
    print("waiver value per week, league mean:", x.groupby("y").wz.mean().round(1).to_dict())
    for c in ("top1", "top2", "top3", "bench$", "bargain"):
        dm = x[c] - x.groupby("y")[c].transform("mean")
        k = dm.notna()
        b = np.polyfit(dm[k], x.z[k], 1)[0]
        r = np.corrcoef(dm[k], x.z[k])[0, 1]
        se = np.sqrt((1 - r * r) / (k.sum() - 2)) / max(abs(r), 1e-9) * abs(b)
        print(f"{c:8s} mean {x[c].mean():6.1f}  slope {b * 10:+.2f} pts/week per extra $10 (se {se * 10:.2f}), corr {r:+.2f}")
    x["bucket"] = x.groupby("y").top2.rank(pct=True).pipe(lambda s: pd.cut(s, [0, 1 / 3, 2 / 3, 1], labels=["balanced", "middle", "stars"]))
    print(x.groupby("bucket", observed=True).agg(top2=("top2", "mean"), bench=("bench$", "mean"), z=("z", "mean"), sem=("z", "sem"), n=("z", "size")).round(2).to_string())
    m = x[x.rid == ME["pvegas"]]
    print("me:", m[["y", "top2", "bench$", "bargain", "z", "wz"]].round(1).to_string(index=False))
