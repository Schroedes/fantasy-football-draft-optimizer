"""What do hundreds of real Chopped (guillotine) leagues show?   python scripts/research/pool_chopped.py

Who gets cut and how well projections flag it; how fast money is really spent; whether spending early, late or big goes with
surviving. Then the simulator's opponents are re-tuned to the real spending pace and the spending plans are run again.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from chopped_history import cut_odds
from data import CACHE, HALF, OFF, players
from leagues import FLEX, best_lineup, projections_table
from pool import leagues

pos = None


def one(o):
    """Team-weeks and claims of one league-season."""
    global pos
    pos = players().pos.to_dict() if pos is None else pos
    lg = o["league"]
    slots = lg["slots"].split(",")
    st = [s for s in slots if s in OFF or s in FLEX]
    bud = lg["waiver_budget"] or 100
    if not o["weekly"] or lg["waiver_type"] != 2:
        return None
    P = projections_table(json.dumps({**HALF, "rec": lg["rec"], "pass_td": lg["pass_td"]}, sort_keys=True), lg["season"])
    alive, rows, bids, spent, cutw = None, [], [], {}, {}
    for w in range(1, (15 if lg["season"] == 2026 else 17) + 1):
        g = {m["rid"]: m for m in o["matchups"].get(str(w)) or []}
        if alive is None:
            alive = {r for r, m in g.items() if m["players"]}
            n0 = len(alive)
        for t in o["tx"].get(str(w)) or []:
            if t["type"] == "waiver" and t["adds"]:
                p, rid = next(iter(t["adds"].items()))
                b = (t["bid"] or 0) / bud
                bids.append({"id": lg["league_id"], "w": w, "rid": rid, "pid": p, "bid": b, "won": t["status"] == "complete"})
                if t["status"] == "complete":
                    spent[rid] = spent.get(rid, 0) + b
        live = {r for r in alive if r in g and g[r]["players"] and g[r]["pts"] > 0}
        if len(live) < 2:
            break
        # the app empties a cut team's roster: a team missing next week was cut this week
        low = min(live, key=lambda r: g[r]["pts"])
        for r in live:
            v = {p: P[w].get(p, 0.0) for p in g[r]["players"] if pos.get(p) in OFF}
            rows.append({"id": lg["league_id"], "y": lg["season"], "w": w, "rid": r, "alive": len(live), "n0": n0, "pts": g[r]["pts"], "proj": best_lineup({p: x for p, x in v.items() if x > 0}, pos, st)[0],
                         "spent": spent.get(r, 0.0), "cut": r == low})
        cutw[low] = w
        alive = live - {low}
    if len(cutw) < 5:
        return None
    return pd.DataFrame(rows), pd.DataFrame(bids)


def verified(o):
    """Share of cuts where the lowest scorer's roster really was emptied the week after."""
    m, ok, n = o["matchups"], 0, 0
    for w in range(1, 10):
        a, b = {x["rid"]: x for x in m.get(str(w)) or []}, {x["rid"]: x for x in m.get(str(w + 1)) or []}
        live = {r: x for r, x in a.items() if x["players"] and x["pts"] > 0}
        gone = [r for r in live if r in b and not b[r]["players"]]
        if len(gone) == 1:
            n += 1
            ok += gone[0] == min(live, key=lambda r: live[r]["pts"])
    return ok, n


if __name__ == "__main__":
    pd.set_option("display.width", 230)
    O = [o for o in leagues((3,), True) if 8 <= o["league"]["teams"] <= 18 and o["league"]["season"] <= 2026]
    v = np.array([verified(o) for o in O]).sum(0)
    with ProcessPoolExecutor(6) as ex:
        R = [r for r in ex.map(one, O, chunksize=4) if r]
    d, b = pd.concat([r[0] for r in R], ignore_index=True), pd.concat([r[1] for r in R], ignore_index=True)
    d.to_parquet(CACHE / "pool_chopped.parquet")
    b.to_parquet(CACHE / "pool_chopped_bids.parquet")
    L = d.groupby("id").agg(y=("y", "first"), n0=("n0", "first"))
    print(f"{len(L)} real Chopped seasons, {d.cut.sum()} cuts; by season {L.y.value_counts().to_dict()}; teams {L.n0.value_counts().to_dict()}")
    print(f"check: lowest scorer was the one emptied in {v[0]} of {v[1]} readable cuts")

    d["rk"] = d.groupby(["id", "w"]).proj.rank()
    c = d[d.cut & (d.alive >= 4)]
    print(f"cut team had one of the two lowest projections in {(c.rk <= 2).mean():.0%} of cuts (chance alone {(2 / c.alive).mean():.0%})")
    d["res"] = d.pts - d.proj
    sd = d.groupby(["id", "w"]).res.transform(lambda x: x - x.mean()).std()
    s = d[(d.alive >= 4) & d.id.isin(np.random.default_rng(0).permutation(L.index)[:60])].copy()
    s["p"] = np.concatenate([pd.Series(cut_odds(g.proj, sd, n=3000), index=g.index) for _, g in s.groupby(["id", "w"])]) if 0 else np.nan
    for _, g in s.groupby(["id", "w"]):
        s.loc[g.index, "p"] = cut_odds(g.proj, sd, n=3000)
    q = s.groupby(pd.cut(s.p, [0, .03, .06, .1, .15, .25, 1]), observed=True).agg(predicted=("p", "mean"), actual=("cut", "mean"), n=("cut", "size"))
    print("predicted risk of being cut against what happened\n" + q.round(3).to_string())

    # spending pace of teams still alive
    a = d.groupby("w").agg(spent=("spent", "mean"), alive=("alive", "mean"))
    print("average share of budget spent by teams still alive, by week:", a.spent.round(2).to_dict())
    tot = b[b.won].groupby(["id", "w"]).bid.sum().unstack(fill_value=0).reindex(columns=range(1, 16), fill_value=0).cumsum(axis=1).div(L.n0, axis=0).mean()
    print("money spent so far, share of all money in the league:", tot.round(2).to_dict())

    # does spending go with lasting? compare teams alive in the same league and week, allowing for how strong they already look
    print("\nteams alive after week w: did those who had spent more last longer? (share of rivals outlived per extra 10% of budget spent)")
    end = d.groupby(["id", "rid"]).w.max().rename("end")
    d = d.join(end, on=["id", "rid"])
    for w in (2, 4, 6, 8, 10):
        z = d[(d.w == w) & ~d.cut & (d.alive >= 4)].copy()
        z["out"] = z.groupby("id").end.rank(pct=True)
        for col in ("out", "spent", "proj"):
            z[col + "_"] = z[col] - z.groupby("id")[col].transform("mean")
        b1 = (z.spent_ * z.out_).sum() / (z.spent_ ** 2).sum()
        X = np.c_[z.spent_, z.proj_]
        b2 = np.linalg.lstsq(X, z.out_, rcond=None)[0]
        ids = z.id.unique()
        g = {k: (np.c_[x.spent_, x.proj_], x.out_.to_numpy()) for k, x in z.groupby("id")}
        rng, bs = np.random.default_rng(0), []
        for _ in range(200):
            k = rng.choice(ids, len(ids))
            A, B = np.concatenate([g[i][0] for i in k]), np.concatenate([g[i][1] for i in k])
            bs.append([(A[:, 0] * B).sum() / (A[:, 0] ** 2).sum(), *np.linalg.lstsq(A, B, rcond=None)[0]])
        se = np.std(bs, 0)
        print(f"  week {w:2d}: {b1 / 10:+.3f} (se {se[0] / 10:.3f}); holding this week's projected lineup equal {b2[0] / 10:+.3f} (se {se[1] / 10:.3f});  10 more projected points {10 * b2[1]:+.3f} (se {10 * se[2]:.3f});  n={len(z)}")
    z = d[(d.w == 4) & ~d.cut].copy()
    z["third"] = z.groupby("id").spent.rank(pct=True, method="first").pipe(lambda s: pd.cut(s, [0, 1 / 3, 2 / 3, 1], labels=["least spent", "middle", "most spent"]))
    z["won"] = z.end == z.groupby("id").end.transform("max")
    print("after week 4, by spending so far:", z.groupby("third", observed=True).agg(spent=("spent", "mean"), won=("won", "mean"), last=("end", "mean"), n=("won", "size")).round(3).to_dict("index"))

    # bids: how much did winners overpay?
    k = b[b.bid > 0].sort_values("bid", ascending=False).groupby(["id", "w", "pid"]).bid.agg(list)
    two = k[k.map(len) >= 2]
    r = two.map(lambda x: x[1] / x[0])
    big = two.map(lambda x: x[0] >= .1)
    print(f"\n{len(k)} players bid on, {len(two)} with a visible losing bid; the runner-up bid a median {r.median():.0%} of the winner ({r[big].median():.0%} when the winner paid 10%+ of budget)")
    if "--sim" in sys.argv:
        import chopped as ch
        from snake import SynthLab, truth_mix
        lab = SynthLab("chopped", [2018, 2019, 2020, 2021, 2022], worlds=250, truth=truth_mix(.6))
        want = tot.reindex(range(2, 13)).to_numpy()
        best = None
        for ag in (8., 13., 20., 28., 40.):
            ch.AGG = ag
            sp = np.cumsum(ch.go(lab, ch.PROP).attrs["sp"])[1:12] / (12 * ch.BUD)
            e = np.abs(sp - want).mean()
            print(f"  opponents' aggression {ag:4.0f}: simulated spending pace {sp.round(2)[[1, 3, 5, 9]]}, real {want.round(2)[[1, 3, 5, 9]]}, gap {e:.3f}")
            best = min(best or (e, ag), (e, ag))
        ch.AGG = best[1]
        print(f"using aggression {best[1]}")
        ch.show({k: ch.go(lab, ch.PROP, *p) for k, p in ch.PLANS.items()}, "typical bidding")
