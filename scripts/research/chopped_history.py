"""What two real Chopped (guillotine) seasons show: who got cut, how predictable it was, and how the money was spent."""
import numpy as np
import pandas as pd

from data import OFF, players
from leagues import FLEX, ME, best_lineup, league, matchups, proj_for, transactions


def table(y):
    lg, mu, tx = league("chopped", y), matchups("chopped", y), transactions("chopped", y)
    pos, P = players().pos.to_dict(), proj_for(lg)
    st = [s for s in lg.starters if s in OFF or s in FLEX]
    last = 15 if y == 2026 else 17
    rows, alive = [], set(mu.rid)
    for w in range(1, last + 1):
        g = mu[(mu.week == w) & mu.rid.isin(alive)]
        if len(g) < 2:
            break
        low = g.loc[g.pts.idxmin(), "rid"]
        for r in g.itertuples():
            rows.append({"y": y, "w": w, "rid": r.rid, "alive": len(g), "pts": r.pts, "proj": best_lineup({p: P[w].get(p, 0.0) for p in r.players if pos.get(p) in OFF and P[w].get(p, 0.0) > 0}, pos, st)[0], "cut": r.rid == low})
        alive.discard(low)
    d = pd.DataFrame(rows)
    t = tx[(tx.status == "complete") & (tx.type == "waiver")]
    bids = [{"y": y, "w": r.week, "rid": rid, "pid": p, "name": players().name.get(p), "bid": r.bid or 0} for r in t.itertuples() for p, rid in r.adds.items()]
    return lg, d, pd.DataFrame(bids)


def cut_odds(proj, sd, bias=1.0, n=20000, seed=3):
    z = np.random.default_rng(seed).normal(size=(n, len(proj))) * sd + np.asarray(proj) * bias
    return np.bincount(z.argmin(1), minlength=len(proj)) / n


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    A = []
    for y in (2025, 2026):
        lg, d, b = table(y)
        A.append(d)
        me = ME["chopped"]
        print(f"\n== {y}: {lg.n} teams, budget {lg.settings.get('waiver_budget')}, me = roster {me}")
        d["rk"] = d.groupby("w").proj.rank()
        c = d[d.cut]
        print("cut teams: " + ", ".join(f"wk{r.w} r{r.rid} proj rank {r.rk:.0f}/{r.alive} ({r.pts:.0f})" for r in c.itertuples()))
        s = b.pivot_table(index="rid", columns="w", values="bid", aggfunc="sum").fillna(0).astype(int)
        s["cut wk"] = c.set_index("rid").w
        print(s.sort_values("cut wk", ascending=False, na_position="first").to_string())
        print("biggest bids:", "; ".join(f"wk{r.w} {r.name_} {r.bid}" for r in b.rename(columns={"name": "name_"}).nlargest(14, "bid").itertuples()))
    d = pd.concat(A)
    d["res"] = d.pts - d.proj
    print("\nactual minus projected (offence only vs whole team): mean %.1f sd %.1f" % (d.res.mean(), d.groupby(["y", "w"]).res.transform(lambda x: x - x.mean()).std()))
    sd = d.groupby(["y", "w"]).res.transform(lambda x: x - x.mean()).std()
    d["p"] = np.nan
    for k, g in d.groupby(["y", "w"]):
        d.loc[(d.y == k[0]) & (d.w == k[1]), "p"] = cut_odds(g.proj, sd)
    d["share"] = 1 / d.alive
    print("log score of the team that was cut: model %.3f, everyone equal %.3f (n=%d weeks)" % (-np.log(d[d.cut].p).mean(), -np.log(d[d.cut].share).mean(), d.cut.sum()))
    m = d[(d.rid == ME["chopped"])]
    print(m[["y", "w", "alive", "proj", "pts", "p", "share", "cut"]].round(2).to_string(index=False))
