"""My draft / waiver / lineup results in every redraft season on record, and what waiver adds were really worth."""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from data import OFF, RES, players
from diagnose import ladder, record
from leagues import ME, league, matchups, points_table, transactions

RED = [("boomers", y) for y in range(2021, 2027)] + [("pvegas", y) for y in range(2021, 2027)] + [("gdk", y) for y in (2021, 2022, 2023)] + [("espn", 2026)]


def mine(job):
    lg, reg, d = ladder(*job)
    me = ME[job[0]]
    if me not in d.index:
        return None
    W, act, ap, med = record(reg, lg.median)
    wk = len(W)
    o = {"league": job[0], "season": job[1], "n": lg.n, "PF rank": int(d.PF.rank(ascending=False)[me]), "xW%": ap[me] / wk, "H2H%": act[me] / wk}
    for c in ("draft", "trades", "waivers", "lineups"):
        o[c] = (d[c][me] - d[c].median()) / wk
        o[c + " pct"] = (d[c] < d[c][me]).mean()
    return o


def adds(job):
    """Every winning claim: weekly points above a free-agent baseline that the player scored in the adder's STARTING lineup."""
    name, y = job
    if name == "espn":
        return None
    lg, mu, tx = league(name, y), matchups(name, y), transactions(name, y)
    pos = players().pos.to_dict()
    A = points_table(lg.scoring, y)
    last = 15 if y == 2026 else 17
    st = {(r.week, r.rid): set(r.starters) for r in mu.itertuples()}
    ow = {(r.week, r.rid): set(r.players) for r in mu.itertuples()}
    fa = {}
    for w in range(1, last + 1):
        owned = set().union(*[ow[k] for k in ow if k[0] == w])
        for q in OFF:
            z = [A[w].get(p, 0.0) for p in A.index if pos.get(p) == q and p not in owned and A.loc[p, range(max(1, w - 3), w + 1)].sum() > 8]
            fa[w, q] = np.mean(sorted(z)[-8:]) * .7 if z else 0.0
    rows = []
    for r in tx[(tx.status == "complete") & tx.type.isin(["waiver", "free_agent"])].itertuples():
        for p, rid in r.adds.items():
            if pos.get(p) not in OFF:
                continue
            v, n = 0.0, 0
            for w in range(r.week, last + 1):
                if p not in ow.get((w, rid), ()):
                    if w > r.week:
                        break
                    continue
                if p in st[w, rid]:
                    v += A[w].get(p, 0.0) - fa[w, pos[p]]
                    n += 1
            rows.append({"league": name, "season": y, "week": r.week, "rid": rid, "pid": p, "bid": r.bid, "type": r.type, "value": v, "starts": n, "budget": lg.settings.get("waiver_budget") or 100, "me": rid == ME[name]})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as ex:
        a = pd.DataFrame([o for o in ex.map(mine, RED) if o])
        t = pd.concat([o for o in ex.map(adds, RED) if o is not None], ignore_index=True)
    pd.set_option("display.width", 200)
    print("points per week versus the median team, by source")
    print(a.round(2).to_string(index=False))
    for c in ("draft", "waivers", "lineups", "trades"):
        print(f"  {c:8s} mean {a[c].mean():+.2f}/wk (se {a[c].std() / np.sqrt(len(a)):.2f}), above median in {(a[c] > 0).sum()}/{len(a)}, mean percentile {a[c + ' pct'].mean():.0%}")
    b = a[a.season < 2026]
    print("  before 2026: draft %+.2f, waivers %+.2f, lineups %+.2f" % (b.draft.mean(), b.waivers.mean(), b.lineups.mean()))
    a.to_csv(RES / "my_history.csv", index=False)
    t["pct"] = t.bid / t.budget
    w = t[t.type == "waiver"].copy()
    w["when"] = pd.cut(w.week, [0, 2, 4, 7, 10, 18], labels=["wk1-2", "3-4", "5-7", "8-10", "11+"])
    w["size"] = pd.cut(w.pct, [-1, 0, .05, .15, .3, 1.01], labels=["$0", "1-5%", "6-15%", "16-30%", "30%+"])
    print("\nvalue of a winning waiver claim (points above free agent while started), all teams")
    print(w.groupby("when", observed=True).value.agg(["mean", "sem", "size"]).join(w.groupby("when", observed=True).value.apply(lambda s: (s > 40).mean()).rename("share 40+ pts")).round(2).to_string())
    print(w.groupby("size", observed=True).value.agg(["mean", "sem", "size"]).round(2).to_string())
    print("free-agent (no bid) adds:", t[t.type == "free_agent"].value.agg(["mean", "size"]).round(2).to_dict())
    m = t.groupby(["league", "season", "rid"]).agg(adds=("value", "size"), value=("value", "sum"), me=("me", "max")).reset_index()
    print("adds per season: me %.1f vs others %.1f | value: me %.0f vs others %.0f" % (m[m.me].adds.mean(), m[~m.me].adds.mean(), m[m.me].value.mean(), m[~m.me].value.mean()))
    spent = w.groupby(["league", "season", "rid", "budget", "me"]).bid.sum().reset_index()
    print("share of FAAB spent: me %.0f%%, others %.0f%%" % (100 * (spent.bid / spent.budget)[spent.me].mean(), 100 * (spent.bid / spent.budget)[~spent.me].mean()))
    e = w[w.week <= 4].groupby(["league", "season", "rid", "budget", "me"]).bid.sum().reset_index()
    print("spent by week 4: me %.0f%%, others %.0f%%" % (100 * e.bid[e.me].sum() / e.budget[e.me].sum(), 100 * e.bid[~e.me].sum() / e.budget[~e.me].sum()))
