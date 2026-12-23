"""Auction findings on other people's real auctions.   python scripts/research/pool_auction.py

1 Are prices above or below a room's usual curve knowledge or noise?   2 Does paying up for stars pay?
3 Replay: each bidding rule sits in a real chair, against the real sale prices, and buys whatever it would have outbid.
Room price here = a curve (ADP -> dollars) learned from OTHER auctions of the same league shape, before that season where possible.
"""
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import sim
import tables
from auction import CAL
from data import CACHE, OFF
from pool import key, leagues, picks, shape
from pool_snake import board
from snake import CAPS, engine_vor, replacement

STEAL = float(os.environ.get("STEAL", .08))  # how far above the sale price the real winner would have gone, on average


def usable():
    out = []
    for o in leagues((0, 1)):
        lg = o["league"]
        if not (8 <= lg["teams"] <= 14) or lg["best_ball"] == 1 or not shape(o) or lg["season"] < 2018:
            continue
        z = picks(o, "auction")
        if z is None:
            continue
        d, p = z
        b = d["settings"].get("budget") or 200
        spent = p.groupby("rid").amount.sum()
        if len(p) < lg["teams"] * 10 or spent.median() < .85 * b or any(k.startswith("budget_") and v != b for k, v in d["settings"].items()):
            continue
        p = p.assign(price=(p.amount * 200 / b).clip(lower=1.0))  # $1 of a $1000 budget is 20 cents here: a $1 floor, or the log curve breaks
        out.append((o, p))
    return out


def sales(U):
    rows = []
    for n, (o, p) in enumerate(U):
        k, c = key(o)
        t = board(k, o["league"]["season"])[0]
        x = p[p.pos.isin(OFF)].copy()
        x["adp"], x["proj"] = x.pid.map(t["df"].adp).fillna(260).clip(upper=260), x.pid.map(t["df"].proj).fillna(0)
        last = 15 if o["league"]["season"] == 2026 else 17
        x["act"] = x.pid.map(pd.Series(t["act"][:, :last].sum(1) * 17 / last, index=t["df"].index)).fillna(0)
        rows.append(x.assign(n=n, y=o["league"]["season"], teams=c.teams, ns=c.teams * (sum(c.ded) + c.flex)))
    return pd.concat(rows)


def design(x):
    """Dollars fall with ADP relative to the number of starting spots in the league."""
    l = np.log(x.adp.to_numpy(float) / x.ns.to_numpy(float) * 96 + 4)
    c = [np.ones(len(x)), l, l ** 2, l ** 3]
    for q in ("QB", "RB", "TE"):
        m = (x.pos == q).to_numpy(float)
        c += [m, m * l]
    return np.stack(c, 1)


def curve(tr):
    X = design(tr)
    b = np.linalg.solve(X.T @ X + 1e-3 * np.eye(X.shape[1]), X.T @ np.log(tr.price - 1 + .5))
    k = (tr.price - 1).sum() / np.clip(np.exp(X @ b) - .5, 0, None).sum()
    return lambda x: 1 + np.clip(np.exp(design(x) @ b) - .5, 0, None) * k


def replay(job):
    n, o, p, mk = job
    k, c = key(o)
    y = o["league"]["season"]
    t, L = board(k, y)
    ids, pos, ded, T = list(t["df"].index), t["pos"], np.array(c.ded), c.teams
    ix = {q: i for i, q in enumerate(ids)}
    R = min(c.rounds, int(p[p.pos.isin(OFF)].groupby("rid").size().max()))
    slots = T * R
    mk = 1 + (mk - 1) * (T * 200 - slots) / (np.sort(mk)[::-1][:slots] - 1).sum()
    v = np.clip(engine_vor(t["df"].proj.to_numpy(), t, c), 0, None)
    app = 1 + v * (T * 200 - slots) / np.sort(v)[::-1][:slots].sum()
    g = .83 * t["df"].proj.to_numpy()
    w = np.clip(g - replacement(g, pos, c)[pos], 0, None)
    own = 1 + w * (T * 200 - slots) / np.sort(w)[::-1][:slots].sum()
    POL = {"app": (app, 1.), "app -10%": (app, .9), "app -20%": (app, .8), "mix": ((own + mk) / 2, 1.), "mix -10%": ((own + mk) / 2, .9), "mix -20%": ((own + mk) / 2, .8), "room price": (mk, 1.), "stars (+)": (app * np.where(app >= 35, 1.15, 1.), 1.)}
    rids = sorted(p.rid.unique())
    P = [(r, ix.get(q), a, z in OFF) for r, q, a, z in zip(p.rid, p.pid, p.price, p.pos)]
    repl = replacement(t["df"].adp_pts.to_numpy(), pos, c) / 16.0
    rows = []
    for a, me in enumerate(rids):
        for nm in ["real manager", *POL]:
            out = {r: [] for r in rids}
            if nm == "real manager":
                for r, i, _, _ in P:
                    if i is not None:
                        out[r].append(i)
            else:
                fair, shade = POL[nm]
                rng = np.random.default_rng(n * 100 + a)
                nst, cnt, money, spent, seen = sum(c.ded) + c.flex, np.zeros(4, np.int64), 200., 0., 0
                kd = sum(1 for r, _, _, off in P if r == me and not off)  # my kicker and defence cost a dollar each
                money -= kd
                rem = sum(mk[i] - 1 for _, i, _, _ in P if i is not None)
                owed, freed = [], []
                for r, i, price, off in P:
                    seen += 1
                    if i is None:
                        spent += price
                        continue
                    q, m = pos[i], len(out[me])
                    infl = max(.3, min(3., (T * 200 - spent - (len(P) - seen + 1)) / max(rem, 1.)))
                    rem -= mk[i] - 1
                    lim, must = 0., int(np.maximum(0, ded - cnt).sum())
                    if m < R and cnt[q] < (3 if q in (0, 3) else 8) and not (must >= R - m and cnt[q] >= ded[q]):
                        st, opn = sim.need_state(cnt, ded, c.flex, q), max(0, nst - m)
                        if st <= 1:
                            z = (fair[i] - 1) * infl
                            z *= max(.6, min(2., ((money - (R - m)) / max(opn, 1)) / max((T * 200 - spent - (len(P) - seen)) / max(1, T * nst - seen + 1), 1.))) ** .5
                            lim = 1 + z * shade
                        else:
                            lim = min(2., 1 + (fair[i] - 1) * infl * CAL["need"][st])
                            if opn == 0:
                                lim = max(lim, min(fair[i] * 1.5, (money - (R - m - 1)) / max(1., (R - m) / 2)))
                        lim = min(lim, money - (R - m - 1))
                    wtp = price if r == me else price * (1 + rng.exponential(STEAL))
                    pay = price if r == me else np.floor(wtp) + 1
                    if lim >= pay:
                        out[me].append(i)
                        cnt[q] += 1
                        money -= pay
                        spent += pay
                        if r != me:
                            owed.append((price, r, q))
                    else:
                        spent += price
                        (freed.append((price, i)) if r == me else out[r].append(i))
                owed.sort(reverse=True)
                freed.sort(reverse=True)
                used = {i for z in out.values() for i in z} | {i for _, i in freed}
                spare = [i for i in range(len(ids)) if i not in used and t["wp"][i, 0] > 0]
                for _, r, q in owed:
                    out[r].append(freed.pop(0)[1] if freed else spare.pop(next((z for z, i in enumerate(spare) if pos[i] == q), 0)))
                while len(out[me]) < R:
                    need = [q for q in range(4) if cnt[q] < ded[q]]
                    z = next((z for z, i in enumerate(spare) if (not need or pos[i] in need) and cnt[pos[i]] < CAPS[pos[i]]), None)
                    if z is None:
                        break
                    i = spare.pop(z)
                    out[me].append(i)
                    cnt[pos[i]] += 1
            ros = np.full((T, max(map(len, out.values()))), -1, np.int64)
            for b, r in enumerate(rids):
                ros[b, :len(out[r])] = out[r]
            S, _ = sim.season(ros, t["act"], t["wp"], pos, L, T, ded, c.flex, 0, n * 31, 2.5, a, 1, 1.0, 1, 1.0, repl, 0)
            pl, C, _ = sim.outcomes(S, T, 14, False, 40, n * 31)
            rows.append({"season": y, "draft": n, "m": nm, "title": 100 * C[a], "playoff": 100 * pl[a], "ppw": S[a].mean(), "teams": T})
    return rows


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    U = usable()
    s = sales(U)
    fam = lambda x: x.groupby("n").ngroups  # noqa: E731
    print(f"{fam(s)} real auctions, {s.groupby(['n', 'rid']).ngroups} teams; by season {s.groupby('y').n.nunique().to_dict()}")
    # leave the whole season out, so no other room of that year leaks in
    s["room"] = np.nan
    for y in s.y.unique():
        s.loc[s.y == y, "room"] = curve(s[s.y != y])(s[s.y == y])
    assert s.room.notna().all()
    s["dev"] = s.price - s.room
    print("price spread around the curve, by curve price:", s.groupby(pd.cut(s.room, [0, 6, 15, 30, 45, 100]), observed=True).dev.std().round(1).to_dict())

    def slopes(x):
        X = np.c_[x.room, x.dev, pd.get_dummies(x.pos).astype(float), pd.get_dummies(x.y).astype(float)]
        return np.linalg.lstsq(X, x.act, rcond=None)[0][:2]
    for lab, x in (("$5+", s[s.room >= 5]), ("$15+", s[s.room >= 15])):
        b = slopes(x)
        ys, rng = x.y.unique(), np.random.default_rng(0)
        bs = [slopes(pd.concat([x[x.y == q] for q in rng.choice(ys, len(ys))])) for _ in range(200)]
        print(f"{lab}: n={len(x)}, season points per curve dollar {b[0]:.2f}, per dollar paid above the curve {b[1]:.2f} (se {np.std([z[1] for z in bs]):.2f}) -> {b[1] / b[0]:.0%} knowledge")
    # stars against balance: roster points by how concentrated the spending was
    e = []
    for (n, r), g in s.groupby(["n", "rid"]):
        a = g.price.sort_values(ascending=False)
        e.append((n, g.y.iloc[0], a.head(2).sum(), g.act.sort_values(ascending=False).head(8).sum() / 17))
    e = pd.DataFrame(e, columns=["n", "y", "top2", "pts"])
    dx, dy = e.top2 - e.groupby("n").top2.transform("mean"), e.pts - e.groupby("n").pts.transform("mean")
    b = (dx * dy).sum() / (dx ** 2).sum()
    se = [((dx * dy)[m].sum() / (dx[m] ** 2).sum()) for m in [e.y == y for y in e.y.unique()]]
    print(f"each extra $10 on the two dearest players: {10 * b:+.2f} points per week from the best eight players; by season {dict(zip(e.y.unique().tolist(), np.round(np.array(se) * 10, 2)))}")
    J = []
    for n, (o, p) in enumerate(U):
        y = o["league"]["season"]
        if y == 2026:
            continue
        k, c = key(o)
        d = board(k, y)[0]["df"]
        x = pd.DataFrame({"adp": d.adp.clip(1, 260), "pos": d.pos, "ns": c.teams * (sum(c.ded) + c.flex)})
        J.append((n, o, p, curve(s[s.y != y])(x)))
    with ProcessPoolExecutor(5) as ex:
        d = pd.DataFrame([r for x in ex.map(replay, J) for r in x])
    d.to_parquet(CACHE / "pool_auction.parquet")
    from pool_snake import table
    print(f"\nreplay: {d.draft.nunique()} auctions, every seat")
    print(table(d, "app").round(2).to_string())
    print("held-back 2023-25")
    print(table(d[d.season >= 2023], "app")[["title %", "gain", "se", "seasons ahead"]].round(2).to_string())
    a = d.groupby(["draft", "m"]).title.mean().unstack()
    print("share of auctions where it beat the app:", ((a.sub(a.app, axis=0)) > 0).mean().round(2).to_dict())
