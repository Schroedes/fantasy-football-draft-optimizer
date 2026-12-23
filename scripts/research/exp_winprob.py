"""(1) Safer or riskier starters according to win probability; (2) what late scratches cost if you set the lineup early.
Real head-to-head matchups in all my leagues; player spread fitted on 2019-2022."""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy.stats import norm

from data import CACHE, HALF, OFF, players
from exp_lineup import model_panel
from leagues import FLEX, available, best_lineup, espn_league, espn_matchups, league, matchups, points_table, projections_table


def spreads():
    d = pd.read_parquet(CACHE / "weekly_models.parquet")
    d = d[d.season.between(2019, 2022) & (d["S+E"] > 4) & (d.gp > 0)]
    return {p: np.polyfit(g["S+E"], (g.act - g["S+E"]).abs() * 1.2533, 1) for p, g in d.groupby("pos")}


def one(job):
    name, season = job
    pos, SP = players().pos.to_dict(), spreads()
    lg = espn_league() if name == "espn" else league(name, season)
    mu = espn_matchups() if name == "espn" else matchups(name, season)
    starters = [s for s in lg.starters if s in OFF or s in FLEX]
    A = points_table(lg.scoring, season)
    ratio = projections_table(json.dumps(lg.scoring, sort_keys=True), season) / projections_table(json.dumps(HALF, sort_keys=True), season).replace(0, np.nan)
    M = model_panel()[season]
    rows = []
    for w, g in mu[mu.week <= (15 if season == 2026 else 17)].groupby("week"):
        m = M.loc[w]
        P = (m["S+E"] * ratio[w].reindex(m.index).fillna(1).clip(.3, 3)).to_dict()
        prev = M[(M.index.get_level_values(0) < w) & (M.index.get_level_values(0) >= w - 3)]["S+E"].groupby(level=1).last().to_dict()
        act = A[w].to_dict()
        sd = lambda p: max(2.0, SP[pos[p]][0] * P[p] + SP[pos[p]][1])  # noqa: E731, B023
        info = {}
        for r in g.itertuples():
            ros = [p for p in r.players if pos.get(p) in OFF and P.get(p, 0) > 0]
            _, ch = best_lineup({p: P[p] for p in ros}, pos, starters)
            # a manager who set the lineup on Friday, unaware of anyone later scratched
            v = {p: P.get(p, 0) or 0 for p in r.players if pos.get(p) in OFF}
            v.update({p: prev[p] for p in v if v[p] <= 0 and p in prev and p in SCR.get((season, w), ())})
            _, early = best_lineup({p: q for p, q in v.items() if q > 0}, pos, starters)
            info[r.rid] = (r.mid, ros, ch, r.pts, sum(act.get(p, 0) for p in early), sum(act.get(p, 0) for p in ch))
        by = {}
        for rid, i in info.items():
            by.setdefault(i[0], []).append(rid)
        for mid, two in by.items():
            if len(two) != 2:
                continue
            for a, b in (two, two[::-1]):
                _, ros, ch, _, early, base = info[a]
                och = info[b][2]
                if len(ch) < len(starters) or len(och) < len(starters):
                    continue
                mo, vo = sum(P[p] for p in och), sum(sd(p) ** 2 for p in och)
                wp = lambda c: norm.cdf((sum(P[p] for p in c) - mo) / np.sqrt(sum(sd(p) ** 2 for p in c) + vo))  # noqa: E731, B023
                cur, w0 = list(ch), wp(ch)
                best = w0
                while True:  # hill-climb over legal single swaps
                    cand = None
                    for i, p in enumerate(cur):
                        for q in ros:
                            if q in cur:
                                continue
                            t = cur[:i] + [q] + cur[i + 1:]
                            if len(best_lineup({z: 1.0 for z in t}, pos, starters)[1]) == len(starters) and wp(t) > best + 1e-6:
                                best, cand = wp(t), t
                    if cand is None:
                        break
                    cur = cand
                oa = info[b][5]
                rows.append({"season": season, "week": w, "p0": w0, "p1": best, "changed": set(cur) != set(ch), "win0": base > oa, "win1": sum(act.get(p, 0) for p in cur) > oa, "early": early - base})
    return pd.DataFrame(rows)


def scratches():
    """Players with no projection that week who were only 'Questionable' (or not listed out) on Friday's report and did not play."""
    from data import RAW, id_maps
    from tables import W
    m, out = id_maps()["gsis"], {}
    for y in range(2018, 2027):
        i = pd.read_parquet(RAW / f"nflverse/injuries_{y}.parquet")
        i = i[i.report_status == "Questionable"]
        for w, p in zip(i.week, i.gsis_id.map(m)):
            if isinstance(p, str):
                out.setdefault((y, int(w)), set()).add(p)
    return out


SCR = scratches()

if __name__ == "__main__":
    jobs = [j for j in available() if j[1] >= 2021 and j[0] != "chopped"] + [("espn", 2026)]
    with ProcessPoolExecutor(6) as ex:
        x = pd.concat(ex.map(one, jobs), ignore_index=True)
    c = x[x.changed]
    d = (c.win1.astype(int) - c.win0.astype(int))
    print(f"{len(x)} matchups; lineup changes in {x.changed.mean():.0%}. Model says win chance rises {100 * (x.p1 - x.p0).mean():.2f} points on average ({100 * (c.p1 - c.p0).mean():.2f} when changed).")
    print(f"actual wins when changed: {100 * d.mean():+.2f} points (se {100 * d.std() / np.sqrt(len(d)):.2f}, n={len(d)})")
    x["bin"] = pd.cut(x.p0, [0, .2, .35, .5, .65, .8, 1])
    print("calibration of predicted win chance:", x.groupby("bin", observed=True).agg(pred=("p0", "mean"), won=("win0", "mean"), n=("p0", "size")).round(2).to_string())
    wk = x.groupby(["season", "week"]).early.mean()
    print(f"setting the lineup on Friday and never checking inactives: {wk.mean():+.2f} points/week (se {wk.std() / np.sqrt(len(wk)):.2f}); affects {(x.early.abs() > .01).mean():.0%} of team-weeks")
