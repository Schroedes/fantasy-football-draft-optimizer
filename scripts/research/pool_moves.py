"""Waivers, trades and lineups in other people's real redraft leagues.   python scripts/research/pool_moves.py [superflex]

1 lineups: does filling FLEX by points, and a second projection source, help on rosters I never used?
2 pickups: which value measure finds the best real free agent (exp_ros.py's test, new leagues)
3 bids: what it takes to win the top free agent, from winning AND losing bids
4 trades: which value measure do real managers agree with, i.e. under which are accepted trades closest to even?
"""
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import exp_lineup
import exp_ros
from crawl import read
from data import CACHE, OFF
from pool import as_league, as_matchups, as_transactions, leagues, shape

BY = {}


def usable():
    return [o["league"]["league_id"] for o in leagues((0,), True) if o["league"]["season"] >= 2021 and shape(o) and o["league"]["best_ball"] != 1 and 8 <= o["league"]["teams"] <= 14]


def superflex():
    """League-seasons with a superflex spot, one per league and season, no individual defenders."""
    from pool import IDP
    return [o["league"]["league_id"] for o in leagues((0, 1, 2), True) if o["league"]["season"] >= 2021 and "SUPER_FLEX" in o["league"]["slots"] and not any(x in o["league"]["slots"].split(",") for x in IDP)]


def lineups_only(i):
    return exp_lineup.one((i, get(i)["league"]["season"]))


def start(ids):
    global PRED
    PRED = pd.read_parquet(CACHE / "ros_preds.parquet")
    exp_ros.PRED = PRED
    exp_lineup.METHODS = ["S", "E", "S+E", "blend3"]
    exp_lineup.ME = defaultdict(lambda: -1)
    for m in (exp_lineup, exp_ros):
        m.league = lambda n, y: as_league(get(n))
        m.matchups = lambda n, y: as_matchups(get(n))
        m.transactions = lambda n, y: as_transactions(get(n))
    exp_lineup.available = lambda: []


def get(i):
    if i not in BY:
        BY.clear()
        BY[i] = read(i)
    return BY[i]


def work(i):
    o = get(i)
    y, lg = o["league"]["season"], o["league"]
    L = exp_lineup.one((i, y))
    P = exp_ros.pickups((i, y)) if lg["waiver_type"] == 2 else None
    d = PRED[PRED.season == y]
    v = {w: g.set_index("pid") for w, g in d.groupby("week")}
    tx, mu = as_transactions(o), as_matchups(o)
    own = {w: set().union(*g.players) for w, g in mu.groupby("week")}
    bud = lg["waiver_budget"] or 100
    B, T = [], []
    if lg["waiver_type"] == 2:
        for w, g in tx[tx.type == "waiver"].groupby("week"):
            if w not in v or w - 1 not in own:
                continue
            f = v[w][~v[w].index.isin(own[w - 1])]
            f = f[f.pos.isin(["RB", "WR", "TE", "QB"])]
            rk = f[exp_ros.BASE].groupby(f.pos).rank(ascending=False)
            bids = defaultdict(dict)
            for r in g.itertuples():
                for p in r.adds:
                    rid = r.rids[0] if r.rids else -1
                    bids[p][rid] = max(bids[p].get(rid, 0), (r.bid or 0) / bud)
            for p in f.index:
                if rk[p] <= 5:
                    b = sorted(bids.get(p, {}).values(), reverse=True)
                    B.append({"id": i, "season": y, "week": w, "pos": f.pos[p], "rank": int(rk[p]), "val": f[exp_ros.BASE][p], "n": len(b), "top": b[0] if b else 0.0, "second": b[1] if len(b) > 1 else 0.0, "fut": f.fut[p]})
    for r in tx[(tx.type == "trade") & (tx.status == "complete")].itertuples():
        a = list(r.adds.items())
        if r.week not in v or r.picks or r.faab or len(a) != 2 or a[0][1] == a[1][1]:
            continue
        x, z = a[0][0], a[1][0]
        if x in v[r.week].index and z in v[r.week].index:
            q = v[r.week]
            T.append({"id": i, "season": y, "week": r.week, "same": q.pos[x] == q.pos[z], **{m: (q[m][x], q[m][z]) for m in exp_ros.METHODS}, "fut": (q.fut[x], q.fut[z]), "p": (q.pos[x], q.pos[z])})
    return L.assign(id=i), P, B, T


if __name__ == "__main__":
    pd.set_option("display.width", 230)
    if "superflex" in sys.argv:
        ids = superflex()
        with ProcessPoolExecutor(6, initializer=start, initargs=(ids,)) as ex:
            L = pd.concat([x for x in ex.map(lineups_only, ids, chunksize=2) if len(x)], ignore_index=True)
        print(f"SUPERFLEX LINEUPS: {L.league.nunique()} league-seasons, {len(L)} team-weeks; by season {L.groupby('season').league.nunique().to_dict()}")
        print(exp_lineup.compare(L, "app (S, flex by VOR)", ["manager", "S", "S+E", "blend3"]).to_string(float_format=lambda v: f"{v:.2f}"))
        sys.exit()
    ids = usable()
    with ProcessPoolExecutor(6, initializer=start, initargs=(ids,)) as ex:
        R = list(ex.map(work, ids, chunksize=2))
    L = pd.concat([r[0] for r in R if len(r[0])], ignore_index=True)
    app = "app (S, flex by VOR)"
    print(f"LINEUPS: {len(ids)} league-seasons I had never used, {len(L)} team-weeks; by season {L.groupby('season').id.nunique().to_dict()}")
    print(exp_lineup.compare(L, app, ["manager", "S", "S+E", "blend3", "hindsight"]).to_string(float_format=lambda v: f"{v:.2f}"))
    w = (L["S+E"] - L["S"]).groupby([L.season, L.week]).mean()
    print(f"second source on top of the FLEX fix {w.mean():+.2f} (se {w.std() / np.sqrt(len(w)):.2f}), by season", w.groupby(level=0).mean().round(2).to_dict())

    P = pd.concat([r[1] for r in R if r[1] is not None and len(r[1])], ignore_index=True)
    s = P.groupby(["season", "m"])[["n", "fut", "n_real", "matched", "real"]].sum()
    print(f"\nPICKUPS: {P.league.nunique()} league-seasons, {int(s.n_real.groupby('season').first().sum())} real adds")
    exp_ros.summary((s.fut / s.n).unstack()[exp_ros.METHODS], exp_ros.APP, "best real free agents, points per week, against the app today")
    q = (s.fut / s.n).unstack()
    for a, b in ((exp_ros.ML4W, exp_ros.BASE), (exp_ros.ML1, exp_ros.FAKE), (exp_ros.BASE, exp_ros.APP), (exp_ros.LIN, exp_ros.BASE)):
        e = q[a] - q[b]
        print(f"  {a} minus {b}: {e.mean():+.2f} (se {e.std() / np.sqrt(len(e)):.2f}), ahead {(e > 0).sum()}/{len(e)}")
    m = (s.matched / s.n_real).unstack()[exp_ros.METHODS]
    m["what managers added"] = (s.real / s.n_real).unstack()[exp_ros.BASE]
    exp_ros.summary(m, exp_ros.BASE, "same number of adds as managers made")

    B = pd.DataFrame([b for r in R for b in r[2]])
    B.to_parquet(CACHE / "pool_bids.parquet")
    print(f"\nBIDS: {B.id.nunique()} leagues, {len(B)} top-five free agents seen, {(B.n > 0).sum()} bid on")
    B["tier"] = pd.cut(B.val, [0, 5, 7, 9, 11, 13, 40])
    B["when"] = pd.cut(B.week, [0, 5, 9, 14], labels=["wk 3-5", "6-9", "10-13"])
    g = B[(B.pos != "QB") & (B.n > 0)].groupby(["when", "tier"], observed=True)
    # the highest rival bid is what I would have had to beat
    print("RB/WR/TE bid on, by the simple formula's value: highest bid as a share of budget")
    print(pd.DataFrame({"n": g.size(), "bidders": g.n.mean(), "half": g.top.median(), "3 in 4": g.top.quantile(.75), "9 in 10": g.top.quantile(.9), "runner-up median": g.second.median(), "later points/wk": g.fut.mean()}).round(3).to_string())
    k = B[(B.n >= 2) & (B.top > 0)]
    print(f"winner paid {k.top.mean():.1%} on average, runner-up offered {k.second.mean():.1%}: {1 - k.second.sum() / k.top.sum():.0%} of the money was not needed")

    T = pd.DataFrame([t for r in R for t in r[3]])
    print(f"\nTRADES: {len(T)} accepted one-for-one trades with both players projected, {T.id.nunique()} leagues, {int(T.same.sum())} at one position")
    T.to_pickle(CACHE / "pool_trades.pkl")
    rng = np.random.default_rng(0)
    for lab, t in (("same position", T[T.same]), ("all", T)):
        out = {}
        for m in exp_ros.METHODS:
            a = np.array(t[m].tolist())
            gap = np.abs(a[:, 0] - a[:, 1]) / a.mean()
            fb = [gap[rng.integers(len(gap), size=len(gap))].mean() for _ in range(300)]
            sh = np.mean([np.abs(a[:, 0] - rng.permutation(a[:, 1])).mean() for _ in range(500)]) / a.mean()  # one shuffle is far too noisy
            out[m] = {"average gap": gap.mean(), "se": np.std(fb), "gap if partners were random": sh, "ratio": gap.mean() / sh}
        print(f"{lab}: how uneven accepted trades look under each measure (lower ratio = closer to how managers think)")
        print(pd.DataFrame(out).T.sort_values("ratio").round(3).to_string())
    # did the side favoured by each measure really win?
    f = np.array(T.fut.tolist())
    # measures differ in spread, so compare the ratios, not the raw gaps
    def ratio(a):
        return np.abs(a[:, 0] - a[:, 1]).mean() / np.abs(a[:, 0][:, None] - a[:, 1][None]).mean()

    for lab, t in (("same position", T[T.same]), ("all", T)):
        for k in (exp_ros.NOW, exp_ros.PRJ, exp_ros.BASE):
            x, z = np.array(t[exp_ros.APP].tolist()), np.array(t[k].tolist())
            bs = [ratio(x[i]) - ratio(z[i]) for i in (rng.integers(len(x), size=len(x)) for _ in range(1000))]
            print(f"  {lab}: ratio under the app {ratio(x):.2f}, under {k} {ratio(z):.2f}; difference {ratio(x) - ratio(z):+.2f}, 95% range {np.percentile(bs, 2.5):+.2f} to {np.percentile(bs, 97.5):+.2f}")
    for m in (exp_ros.APP, exp_ros.BASE, exp_ros.ML4W, exp_ros.NOW):
        a = np.array(T[m].tolist())
        d = a[:, 0] - a[:, 1]
        big = np.abs(d) >= np.median(np.abs(d))
        g = np.sign(d[big]) * (f[big, 0] - f[big, 1])
        print(f"  taking the side {m} prefers (clearer half): {g.mean():+.2f} points per week (se {g.std() / np.sqrt(len(g)):.2f}), right {np.mean(g > 0):.0%}")
