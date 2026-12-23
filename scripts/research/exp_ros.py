"""Do machine learning and nflverse data help pick free agents and trade targets, i.e. predict the REST of the season?

    python scripts/research/exp_ros.py [first random seed]

A row is a player projected to play in week w, seen just before that week. Target: points per week from w to the end of the
fantasy season, counting missed weeks as zero. Every test season 2021-2026 is predicted by models that saw earlier seasons only,
except "weekly", which also learns from this season, but only from four-week windows that had already finished.
"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import sim
from data import CACHE, OFF, RES, players
from exp_ml import fit
from leagues import available, espn_matchups, matchups, transactions
from tables import build

K = 4
BASE, APP, PRJ, NOW = "simple half-and-half", "app today", "preseason + projections", "this week's projection"
ML0, ML1, ML4, ML4W, FACT = "ML, no nflverse", "ML + nflverse", "ML + nflverse, 4-week target", "ML + nflverse, 4-week target, learns weekly", "half-and-half + expected points"
LIN, FAKE = "fitted formula, no nflverse", "ML + scrambled nflverse (placebo)"
METHODS = [APP, BASE, PRJ, NOW, LIN, FACT, ML0, FAKE, ML1, ML4, ML4W]
CORE = ["S", "E", "avg", "app", "prj", "half", "pre", "adp_pts", "week", "posn", "age", "l3_act", "ytd_act", "ytd_err"]
TOP = {"QB": 1, "RB": 3, "WR": 3, "TE": 1}
STARTERS = {"QB": 12, "RB": 30, "WR": 36, "TE": 12}
REDRAFT = [(n, y) for n, y in available() if n in ("boomers", "pvegas") and y >= 2021 or n == "gdk" and y <= 2023] + [("espn", 2026)]


def last_week(y):
    return 15 if y == 2026 else 17


def make_panel():
    d = pd.read_parquet(CACHE / "ml_panel.parquet")
    pl, out = players(), []
    for y, g in d.groupby("season"):
        L = last_week(y)
        t = build("boomers", y)["df"]
        t = t[(t.proj > 40) | (t.adp < 260)]  # the board also holds players who only mattered later; hide that they were on it
        ids = sorted(set(g.pid))
        act = g.pivot_table(index="pid", columns="week", values="act").reindex(index=ids, columns=range(1, 18)).fillna(0.0).to_numpy()
        wp = g.pivot_table(index="pid", columns="week", values="avg").reindex(index=ids, columns=range(1, 18)).fillna(0.0).to_numpy()
        pre, adp = t.proj.reindex(ids).fillna(0).to_numpy() / 17, t.adp_pts.reindex(ids).fillna(0).to_numpy() / 16
        app = np.zeros_like(act)
        for w in range(17):  # column w = before week w+1, uses weeks 1..w
            k = K / (K + w)
            app[:, w] = k * pre + (1 - k) * (act[:, :w].sum(1) / w if w else 0)
        prj = sim.ros_level(wp, adp)
        ix = {p: i for i, p in enumerate(ids)}
        g = g[(g.avg > 0) & (g.week >= 3) & (g.week <= L - 4)].copy()
        i, w = g.pid.map(ix).to_numpy(), g.week.to_numpy() - 1
        g["app"], g["prj"], g["pre"], g["adp_pts"] = app[i, w], prj[i, w], pre[i], adp[i]
        c = np.c_[np.zeros(len(ids)), act.cumsum(1)]
        g["fut"] = (c[i, L] - c[i, w]) / (L - w)
        g["fut4"] = (c[i, w + 4] - c[i, w]) / 4
        g["age"] = y + .7 - pd.to_datetime(g.pid.map(pl.birth), errors="coerce").dt.year
        out.append(g)
    d = pd.concat(out).reset_index(drop=True)
    d["half"] = (d.app + d.prj) / 2
    return d


def predict(job):
    y, s0 = job
    d = pd.read_parquet(CACHE / "ros_panel.parquet")
    new = [c for c in d if c.startswith(("n_", "vacated_"))] + ["l3_xfp", "ytd_xfp", "l3_snap", "ytd_snap", "l3_tgt", "l3_car"]
    ok = d[["half", "avg"]].max(axis=1) >= 2
    past, now = d[ok & (d.season < y)], d[d.season == y].copy()

    def bag(tr, F, target):
        return [fit(tr[F], tr[target] - tr.half, seed=s, jobs=2) for s in range(s0, s0 + 3)]

    def use(ms, te, F):
        return (te.half + np.mean([m.predict(te[F]) for m in ms], axis=0)).clip(lower=0)
    now[ML0] = use(bag(past, CORE, "fut"), now, CORE)
    now[ML1] = use(bag(past, CORE + new, "fut"), now, CORE + new)
    # placebo: same columns, handed to a random player at the same position that week
    fake = d[ok | (d.season == y)].copy()
    fake["key"] = np.random.default_rng(s0).random(len(fake))
    grp = ["season", "week", "pos"]
    fake[new] = fake.sort_values([*grp, "key"])[new].set_axis(fake.sort_values(grp, kind="stable").index)
    now[FAKE] = use(bag(fake[fake.season < y], CORE + new, "fut"), fake[fake.season == y], CORE + new)
    now[ML4] = use(bag(past, CORE + new, "fut4"), now, CORE + new)
    for w in sorted(now.week.unique()):
        te = now[now.week == w]
        now.loc[te.index, ML4W] = use(bag(known(d[ok], y, w), CORE + new, "fut4"), te, CORE + new)
    # best straight-line mix of the simple values, fitted per position on earlier seasons
    Z = ["app", "prj", "avg", "pre", "adp_pts"]
    now[LIN] = now.half
    for p in OFF:
        t, m = past[past.pos == p], now.pos == p
        b = np.linalg.lstsq(np.c_[t[Z], np.ones(len(t))], t.fut, rcond=None)[0]
        now.loc[m, LIN] = np.c_[now.loc[m, Z], np.ones(m.sum())] @ b
    # one honest number: how far expected points run ahead of real points
    now[FACT] = now.half
    for p in OFF:
        t = past[(past.pos == p) & past.ytd_xfp.notna()]
        b = np.polyfit(t.ytd_xfp - t.ytd_act, t.fut - t.half, 1)[0]
        m = now.pos == p
        now.loc[m, FACT] = now.half[m] + b * (now.ytd_xfp - now.ytd_act)[m].fillna(0)
    now[APP], now[BASE], now[PRJ], now[NOW] = now.app, now.half, now.prj, now.avg
    return now


def known(d, y, w):
    """Rows whose four-week outcome was complete before week w of season y."""
    return d[(d.season < y) | ((d.season == y) & (d.week + 3 < w))]


def summary(x, base, title, digits=2):
    """x: one row per (season, ...) with a column per method, already averaged within season."""
    r = {}
    for c in x:
        e = x[c] - x[base]
        h = e.loc[2023:]
        r[c] = {"mean": x[c].mean(), "vs simple": e.mean(), "se": e.std() / np.sqrt(len(e)), "seasons ahead": f"{(e > 1e-9).sum()}/{len(e)}", "2023-26": h.mean(), **{str(k): v for k, v in e.items()}}
    print(f"\n{title}")
    print(pd.DataFrame(r).T.to_string(float_format=lambda v: f"{v:.{digits}f}"))
    return pd.DataFrame(r).T


def pickups(job):
    """The best available player by each method, among players nobody in that league owned a week earlier."""
    name, y = job
    d = PRED[PRED.season == y]
    mu = espn_matchups() if name == "espn" else matchups(name, y)
    owned = {w: set().union(*g.players) for w, g in mu.groupby("week")}
    tx = None if name == "espn" else transactions(name, y)
    rows = []
    for w, g in d.groupby("week"):
        if w - 1 not in owned:
            continue
        g = g.assign(hit=[r <= STARTERS[p] for r, p in zip(g.groupby("pos").fut.rank(ascending=False), g.pos)])
        fa = g[~g.pid.isin(owned[w - 1])]
        real = set()
        if tx is not None:
            for a in tx[(tx.week == w) & (tx.status == "complete") & tx.type.isin(["waiver", "free_agent"])].adds:
                real |= set(a)
        for p, z in fa.groupby("pos"):
            mine = z[z.pid.isin(real)]
            for m in METHODS:
                s = z.sort_values([m, "pid"], ascending=[False, True])
                t, u = s.head(TOP[p]), s.head(len(mine))
                rows.append({"league": name, "season": y, "week": w, "pos": p, "m": m, "n": len(t), "fut": t.fut.sum(), "hit": t.hit.sum(), "n_real": len(mine), "matched": u.fut.sum(), "real": mine.fut.sum()})
    return pd.DataFrame(rows)


def swaps(d, market, gap=1.0, top=.2):
    """Trade targets: pairs at one position that `market` values within `gap` points. Each method backs one side; keep its strongest 20%."""
    rows = []
    for (y, w, p), g in d.groupby(["season", "week", "pos"]):
        g = g.nlargest(int(STARTERS[p] * 1.5), market)
        i, j = np.triu_indices(len(g), 1)
        mk, f = g[market].to_numpy(), g.fut.to_numpy()
        near = np.abs(mk[i] - mk[j]) < gap
        i, j = i[near], j[near]
        for m in METHODS:
            if m == market:
                continue
            v = g[m].to_numpy()
            e = (v[i] - mk[i]) - (v[j] - mk[j])
            k = np.argsort(-np.abs(e), kind="stable")[: max(1, int(top * len(e)))]
            won = np.sign(e[k]) * (f[i[k]] - f[j[k]])
            rows.append({"season": y, "week": w, "pos": p, "m": m, "gain": won.mean(), "right": (won > 0).mean()})
    return pd.DataFrame(rows)


def start(p):
    global PRED
    PRED = p


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    pd.set_option("display.width", 250)
    make_panel().to_parquet(CACHE / "ros_panel.parquet")
    with ProcessPoolExecutor(4) as ex:
        P = pd.concat(ex.map(predict, [(y, seed) for y in range(2021, 2027)]), ignore_index=True)
    P.to_parquet(CACHE / "ros_preds.parquet")
    rel = P[P[["app", "prj"]].max(axis=1) > 4]
    rho = rel.groupby(["season", "week", "pos"]).apply(lambda g: pd.Series({m: g[m].corr(g.fut, method="spearman") for m in METHODS}), include_groups=False).groupby("season").mean()
    T = {"accuracy": summary(rho, BASE, f"rank correlation with rest-of-season points, {len(rel)} player-weeks", 3)}
    with ProcessPoolExecutor(6, initializer=start, initargs=(P,)) as ex:
        a = pd.concat(ex.map(pickups, REDRAFT), ignore_index=True)
    s = a.groupby(["season", "m"])[["n", "fut", "hit", "n_real", "matched", "real"]].sum()
    print(f"\n{len(REDRAFT)} league-seasons, {a.groupby(['league', 'season', 'week']).ngroups} league-weeks, {int(s.n_real.groupby('season').first().sum())} real adds")
    for q in OFF:
        z = a[a.pos == q].groupby("m")[["fut", "n", "hit"]].sum()
        print(q, (z.fut / z.n).round(2).to_dict())
    T["pickups"] = summary((s.fut / s.n).unstack()[METHODS], BASE, "points per week of the best real free agents")
    T["hits"] = summary((s.hit / s.n).unstack()[METHODS], BASE, "share of those who were starters from then on", 3)
    m = (s.matched / s.n_real).unstack()[METHODS]
    m["what managers added"] = (s.real / s.n_real).unstack()[BASE]
    T["matched"] = summary(m, BASE, "same number of adds at the same positions as managers really made")
    for mk in (BASE, APP, LIN, NOW):
        raw = swaps(P, mk)
        z = raw.groupby(["season", "m"])[["gain", "right"]].mean()
        g = z.gain.unstack()
        g[f"(zero) {mk}"] = 0.0
        T["swaps " + mk] = summary(g, f"(zero) {mk}", f"trade pairs valued equally by: {mk}. points per week gained by backing each method")
        print("share right:", z.right.groupby("m").mean().round(3).to_dict())
        if mk in (BASE, LIN):
            q = raw[raw.m.isin([ML1, ML4W])]
            print("by position:", q.groupby(["m", "pos"]).gain.mean().unstack().round(2).to_dict("index"))
            print("by week:", q.groupby(["m", pd.cut(q.week, [0, 5, 9, 14], labels=["3-5", "6-9", "10-13"])], observed=True).gain.mean().unstack().round(2).to_dict("index"))
            for b in (LIN, NOW, ML0, FAKE):
                if b in g:
                    e = g[ML4W] - g[b]
                    print(f"  weekly ML minus {b}: {e.mean():+.2f} (se {e.std() / np.sqrt(len(e)):.2f}), ahead {(e > 0).sum()}/6")
    pd.concat(T).to_csv(RES / "ros_ml.csv")
