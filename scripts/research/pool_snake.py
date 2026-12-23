"""Do my snake findings hold in other people's real drafts?

    python scripts/research/pool_snake.py opponents    refit how people draft on hundreds of drafts; compare with the fit from my 13
    python scripts/research/pool_snake.py replay       put each strategy into real seats of real drafts
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

import numpy as np
import pandas as pd

import opponents as opp
import sim
import tables
from data import OFF, RES, players
from pool import key, leagues, picks, shape
from snake import CAPS, TOOL_BENCH, anchored, replacement, tool

CAP = 80
proj = lambda t: .83 * t["df"].proj.to_numpy()  # noqa: E731


def usable():
    out = []
    for o in leagues((0,)):
        lg = o["league"]
        if lg["teams"] in (10, 12) and lg["best_ball"] != 1 and shape(o) and shape(o)[1] >= 1 and lg["season"] >= 2018:
            z = picks(o, "snake")
            if z and len(z[1]) >= lg["teams"] * 12:
                out.append((o, z[1]))
    return out


def records(job):
    """One record per pick, as in opponents.py."""
    o, pk = job
    lg = o["league"]
    adp = opp.adp_series(lg["season"], "adp_ppr" if lg["rec"] >= 1 else "adp_half_ppr")
    if adp is None:
        return []
    pos = players().pos
    adp = adp[[pos.get(p) in OFF for p in adp.index]].sort_values()
    ded, flex, _ = shape(o)
    ids, vals, ps = list(adp.index), adp.to_numpy(), np.array([OFF.index(pos[p]) for p in adp.index])
    ix, gone, cnt, out, n = {p: i for i, p in enumerate(ids)}, np.zeros(len(ids), bool), {}, [], 0
    for r in pk.itertuples():
        c = cnt.setdefault(r.rid, np.zeros(4, np.int64))
        if r.pos not in OFF:
            continue
        if r.pid in ix:
            j = ix[r.pid]
            av = np.flatnonzero(~gone)[:opp.K]
            n += 1
            if j in av:
                st = [sim.need_state(c, np.array(ded), flex, q) for q in range(4)]
                out.append((lg["league_id"], n, vals[av], ps[av], int(np.flatnonzero(av == j)[0]), st, 0))
            gone[j] = True
        c[OFF.index(r.pos)] += 1
    return out


def fit_opponents():
    U = usable()
    rng = np.random.default_rng(0)
    pickd = rng.permutation(len(U))[:300]
    with ProcessPoolExecutor(6) as ex:
        R = [r for r in ex.map(records, [U[i] for i in pickd], chunksize=10) if r]
    a, b = R[::2], R[1::2]
    A = opp.pack([x for r in a for x in r])
    th = opp.fit(A)
    m = json.loads((RES / "opponent_model.json").read_text())
    mine = np.r_[np.log(m["t0"]), np.log(m["t1"]), np.array(m["need"]).ravel()]
    rows = []
    for r in b:
        D = opp.pack(r)
        rows.append([opp.nll(None, D, False, tau=8.0), opp.nll(mine, D, ridge=0), opp.nll(th, D, ridge=0), len(r)])
    x = np.array(rows)
    print(f"{len(U)} usable drafts; fitted on {len(a)}, tested on {len(b)} others ({int(x[:, 3].sum())} picks)")
    print("error per pick on the test drafts: app %.3f | fitted on my 13 drafts %.3f | fitted on the pool %.3f" % tuple(np.average(x[:, :3], axis=0, weights=x[:, 3])))
    print("my-13 model beats the app's in %d of %d drafts" % ((x[:, 1] < x[:, 0]).sum(), len(x)))
    t = np.exp(th[:2])
    print("typical spread at pick 12/60/120: mine", [round(m["t0"] + m["t1"] * k, 1) for k in (12, 60, 120)], "pool", [round(t[0] + t[1] * k, 1) for k in (12, 60, 120)])
    print(pd.DataFrame(th[2:].reshape(4, 3), index=OFF, columns=["only flex open", "1st bench tier", "2nd bench tier"]).round(2).to_string())
    (RES / "opponent_model_pool.json").write_text(json.dumps({"t0": t[0], "t1": t[1], "need": th[2:].reshape(4, 3).tolist()}))


POL = {"tool": lambda t, c: tool(t, c), "proposed 50/50": anchored(.5, proj, look=.5), "25% value": anchored(.25, proj, look=.5), "75% value": anchored(.75, proj, look=.5),
       "room's ADP": lambda t, c: {"mode": 0, "val": t["df"].adp.to_numpy(float)}, "50/50, no waiting": anchored(.5, proj, look=0.),
       # the same two rules fed dated expert ranks: 2023's projections are damaged and had to be rebuilt from week 1
       "tool on dated ranks": lambda t, c: tool(t, c, "ecr_pts"), "50/50 on dated ranks": anchored(.5, lambda t: t["df"].ecr_pts.to_numpy(), look=.5)}


@lru_cache(maxsize=None)
def board(k, y):
    t = tables.build(k, y)
    return t, sim.ros_level(t["wp"], t["df"].adp_pts.to_numpy() / 16.0)


def replay(job):
    n, o, pk = job
    k, c = key(o)
    y = o["league"]["season"]
    t, L = board(k, y)
    adp, pos, ded = t["df"].adp.to_numpy(float), t["pos"], np.array(c.ded)
    ix = {p: i for i, p in enumerate(t["df"].index)}
    P = [(q, r, ix.get(p)) for q, r, p in zip(pk.pick, pk.rid, pk.pid)]
    P = [z for z in P if z[2] is not None]
    rids = sorted({r for _, r, _ in P})
    T = c.teams
    if len(rids) != T:
        return []
    t0, t1, need = sim.opponent_params()
    repl = replacement(t["df"].adp_pts.to_numpy(), pos, c) / 16.0
    rows = []
    for s in range(6):
        me = rids[(n + s * (T // 6)) % T]
        mine = [q for q, r, _ in P if r == me]
        for nm in ["real manager", "average opponent", *POL]:
            taken, cnt, out = np.zeros(len(adp), bool), {r: np.zeros(4, np.int64) for r in rids}, {r: [] for r in rids}
            if nm in POL:
                p = {"bench_w": TOOL_BENCH, "look": 0.0, "caps": CAPS, **POL[nm](t, c)}
                val = np.asarray(p["val"], float) + (6.0 * np.array([sim.normal(n * 31 + s, 3000, i) for i in range(len(adp))]) if p["mode"] else 0)
            for q, r, i in P:
                if r == me and nm == "average opponent":
                    i = sim.opp_pick(adp, pos, taken, cnt[r], ded, c.flex, t0, t1, need, n * 31 + s, q)
                elif r == me and nm != "real manager":
                    later = [m for m in mine if m > q]
                    i = sim.my_pick(p["mode"], val, np.asarray(p["bench_w"], float), .85, adp, pos, taken, cnt[r], ded, c.flex, t0, t1, 0, q - 1, later[0] - 1 if later else q, p["look"], p["caps"], 1 + len(later))
                elif taken[i]:
                    i = sim.opp_pick(adp, pos, taken, cnt[r], ded, c.flex, t0, t1, need, n * 31 + s, q)
                if i < 0:
                    continue
                taken[i] = True
                cnt[r][pos[i]] += 1
                out[r].append(i)
            ros = np.full((T, max(map(len, out.values()))), -1, np.int64)
            for a, r in enumerate(rids):
                ros[a, :len(out[r])] = out[r]
            a = rids.index(me)
            S, _ = sim.season(ros, t["act"], t["wp"], pos, L, T, ded, c.flex, 0, n * 31 + s, 2.5, a, 1, 1.0, 1, 1.0, repl, 0)
            P_, C, _ = sim.outcomes(S, T, 14, False, 60, n * 31 + s)
            rows.append({"season": y, "k": k, "draft": n, "m": nm, "title": 100 * C[a], "playoff": 100 * P_[a], "ppw": S[a].mean(), "teams": T})
    return rows


def table(d, base):
    r = {}
    a = d.groupby(["season", "m"])[["title", "ppw"]].mean().unstack()
    for m in d.m.unique():
        e = a["title"][m] - a["title"][base]
        w = a["ppw"][m] - a["ppw"][base]
        r[m] = {"title %": a["title"][m].mean(), "gain": e.mean(), "se": e.std() / np.sqrt(len(e)), "seasons ahead": f"{(e > 0).sum()}/{len(e)}", "pts/week": w.mean(), "se ": w.std() / np.sqrt(len(w)), **{str(k): v for k, v in e.items()}}
    return pd.DataFrame(r).T


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    if sys.argv[1] == "opponents":
        fit_opponents()
    else:
        U = [(o, p) for o, p in usable() if o["league"]["season"] <= 2025]
        rng = np.random.default_rng(1)
        J = []
        for y in sorted({o["league"]["season"] for o, _ in U}):  # capped per season: more drafts would not add seasons
            z = [u for u in U if u[0]["league"]["season"] == y]
            J += [z[i] for i in rng.permutation(len(z))[:CAP]]
        combos = sorted({(key(o)[0], o["league"]["season"]) for o, _ in J})
        for k, _ in combos:
            tables.curve_points(k, 2026)
        with ProcessPoolExecutor(6) as ex:
            d = pd.DataFrame([r for x in ex.map(replay, [(n, *j) for n, j in enumerate(J)], chunksize=4) for r in x])
        n = d.groupby("season").draft.nunique()
        print(f"{d.draft.nunique()} real drafts, 6 seats each; by season {n.to_dict()}")
        d = d[d.season.isin(n[n >= 5].index)]
        print(table(d, "tool").round(2).to_string())
        print("\nheld-back seasons 2023-25")
        print(table(d[d.season >= 2023], "tool")[["title %", "gain", "se", "seasons ahead"]].round(2).to_string())
        print("\nfed dated expert ranks instead of projections (all seasons clean)")
        q = d[d.m.isin(["tool on dated ranks", "50/50 on dated ranks", "room's ADP"])]
        print(table(q, "tool on dated ranks").round(2).to_string())
        print("\nby scoring: gain of 50/50 over tool", {k: table(g, "tool").loc["proposed 50/50", ["gain", "se", "seasons ahead"]].tolist() for k, g in d.groupby("k")})
        x = d.pivot_table(index=["season", "draft"], columns="m", values="title")
        print("without 2023:", table(d[d.season != 2023], "tool").loc["proposed 50/50", ["gain", "se", "seasons ahead"]].tolist(), "| share of drafts where 50/50 beat the tool", round(float((x["proposed 50/50"] > x["tool"]).mean()), 2))
        d.to_parquet(RES / "cache/pool_snake.parquet")
