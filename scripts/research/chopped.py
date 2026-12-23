"""Chopped (guillotine) simulator: lowest score is cut each week, their players go to a sealed-bid FAAB auction.

    python scripts/research/chopped.py           # draft style, lineup style and spending plans, 600 simulated seasons
    python scripts/research/chopped.py --real    # same on the real 2018-2025 seasons
Opponents bid in proportion to how much a player improves their lineup, with wide noise; the overall spending pace is
matched to my two real Chopped seasons. Only relative differences between plans mean anything.
"""
import sys

import numpy as np
import pandas as pd
from numba import njit, prange

import sim
from sim import W, h01, lineup, normal
from snake import Lab, SynthLab, anchored, tool, truth_mix, adp_policy

BUD = 1000.0


@njit(cache=True)
def strength(buf, n, lev, pos, ded, flex, sf, ch):
    k = lineup(buf, n, lev, pos, ded, flex, sf, ch)
    s = 0.0
    for z in range(k):
        s += lev[ch[z]]
    return s


@njit(cache=True)
def play(ros0, act, wp, pos, L, T, ded, flex, sf, seed, opp_sd, me, agg, noise, plan, scale, reserve, repl):
    """plan[w]: my bid as a multiple of a typical opponent's; reserve[w]: money I will not go below that week.
    Returns week I was cut (T-1 = won), spend per week by opponents, my spend per week."""
    N, R = len(pos), ros0.shape[1]
    ros = ros0.copy()
    alive = np.ones(T, np.bool_)
    money = np.full(T, BUD)
    owned = np.zeros(N, np.bool_)
    for t in range(T):
        for j in range(R):
            if ros[t, j] >= 0:
                owned[ros[t, j]] = True
    ch, buf, v = np.zeros(R + 1, np.int64), np.zeros(R + 1, np.int64), np.zeros(N)
    spend = np.zeros((2, T))
    lev = np.zeros(N)
    rel = np.zeros(N, np.bool_)
    for w in range(min(T - 1, W)):
        for i in range(N):
            lev[i] = L[i, w]
        if w > 0:
            # auction of released players, best first
            for _ in range(12):
                b, bi = 0.0, -1
                for i in range(N):
                    if rel[i] and lev[i] - repl[pos[i]] > b:
                        b, bi = lev[i] - repl[pos[i]], i
                if bi < 0:
                    break
                rel[bi] = False
                hi, ht = 0.0, -1
                for t in range(T):
                    if not alive[t]:
                        continue
                    n = 0
                    for j in range(R):
                        if ros[t, j] >= 0:
                            buf[n] = ros[t, j]
                            n += 1
                    s0 = strength(buf, n, lev, pos, ded, flex, sf, ch)
                    buf[n] = bi
                    g = strength(buf, n + 1, lev, pos, ded, flex, sf, ch) - s0
                    if g <= .3:
                        continue
                    if t == me:
                        x = min(agg * g * plan[w], money[t] - reserve[w])
                    else:
                        if h01(seed, 6000 + w, bi, t) < .35:  # not paying attention
                            continue
                        x = min(money[t], agg * g * np.exp(noise * normal(seed, 6100 + w, bi, t)))
                    if x > hi:
                        hi, ht = x, t
                if ht >= 0:
                    d, dj = 1e18, 0
                    for j in range(R):
                        p = ros[ht, j]
                        x = -1.0 if p < 0 else lev[p] - repl[pos[p]] + (100. if wp[p, w] > 0 and lev[p] > 12 else 0.)
                        if x < d:
                            d, dj = x, j
                    if ros[ht, dj] >= 0:
                        owned[ros[ht, dj]] = False
                    ros[ht, dj] = bi
                    owned[bi] = True
                    money[ht] -= hi
                    spend[1 if ht == me else 0, w] += hi
            order = np.argsort(np.array([h01(seed, 500 + w, t) for t in range(T)]))
            for t in order:
                if not alive[t]:
                    continue
                # one free pickup: fill a hole this week, else the best improvement of a point or more
                n = 0
                cn = np.zeros(4, np.int64)
                for j in range(R):
                    p = ros[t, j]
                    if p >= 0 and wp[p, w] > 0:
                        cn[pos[p]] += 1
                hole = -1
                for q in range(4):
                    if cn[q] < ded[q]:
                        hole = q
                b, bi = -1e18, -1
                for i in range(N):
                    if owned[i] or wp[i, w] <= 0 or (hole >= 0 and pos[i] != hole):
                        continue
                    x = wp[i, w] if hole >= 0 else lev[i] - repl[pos[i]]
                    if x > b:
                        b, bi = x, i
                if bi < 0:
                    continue
                tot = np.zeros(4, np.int64)
                for j in range(R):
                    if ros[t, j] >= 0:
                        tot[pos[ros[t, j]]] += 1
                d, dj = 1e18, -1
                for j in range(R):
                    p = ros[t, j]
                    if p >= 0 and not (tot[pos[p]] <= ded[pos[p]] and pos[p] != pos[bi]):
                        x = lev[p] - repl[pos[p]]
                        if x < d:
                            d, dj = x, j
                if dj < 0 or (hole < 0 and b < d + 1.0):
                    continue
                owned[ros[t, dj]] = False
                ros[t, dj] = bi
                owned[bi] = True
        lo, lt = 1e18, -1
        for t in range(T):
            if not alive[t]:
                continue
            n = 0
            for j in range(R):
                p = ros[t, j]
                if p >= 0:
                    buf[n] = p
                    n += 1
                    v[p] = wp[p, w]
                    if v[p] > 0 and t != me and opp_sd > 0:
                        v[p] = max(.05, v[p] + opp_sd * normal(seed, 900 + w, p))
            k = lineup(buf, n, v, pos, ded, flex, sf, ch)
            s = 0.0
            for z in range(k):
                s += act[ch[z], w]
            if s < lo:
                lo, lt = s, t
        alive[lt] = False
        if lt == me:
            return w, spend
        for i in range(N):
            rel[i] = False
        for j in range(R):
            if ros[lt, j] >= 0:
                rel[ros[lt, j]] = True
                owned[ros[lt, j]] = False
        for i in range(N):
            if rel[i] and w + 1 < W and lev[i] <= repl[pos[i]]:
                rel[i] = False
    return T - 1, spend


@njit(cache=True, parallel=True)
def many(adp, act, wp, pos, L, T, rounds, ded, flex, sf, need, t0, t1, seeds, slots, mode, val, bw, look, caps, opp_sd, agg, noise, plan, scale, reserve, repl, jitter):
    M = len(seeds)
    out = np.zeros((M, 4 + 2 * T))
    z = np.zeros((1, 1))
    for m in prange(M):
        vv = val.copy()
        if jitter > 0 and mode > 0:
            for i in range(len(vv)):
                vv[i] += jitter * normal(seeds[m], 3000, i)
        ros = sim.draft_one(adp, pos, T, rounds, ded, flex + sf, need, t0, t1, seeds[m], slots[m], mode, vv, bw, .85, look, caps, z, z, np.zeros(4), 0., adp, t0, t1, 0)
        wk, sp = play(ros[:, :rounds], act, wp, pos, L, T, ded, flex, sf, seeds[m], opp_sd, slots[m], agg, noise, plan, scale, reserve, repl)
        out[m, 0], out[m, 1], out[m, 2] = wk, wk == T - 1, wk >= T - 4
        out[m, 4:4 + T], out[m, 4 + T:] = sp[0], sp[1]
    return out


AGG, NOISE = 13.0, 1.1


def go(lab, draft, plan=None, reserve=None, opp_sd=2.5, jitter=0.0):
    c = lab.cfg
    plan = np.ones(c.teams) if plan is None else np.asarray(plan, float)
    reserve = np.zeros(c.teams) if reserve is None else np.asarray(reserve, float)
    out, sp, memo = [], [], {}
    slots = np.tile(np.arange(c.teams), lab.reps)
    seeds = np.repeat(np.arange(lab.reps), c.teams) * 7919 + lab.seed0
    for y in lab.seasons:
        t = lab.tabs[y]
        s = t["season"]
        if s not in memo:
            memo[s] = {"bench_w": np.full(4, .15), "look": 0.0, "caps": np.array([2, 7, 7, 2]), **draft(t, c)}
        p = memo[s]
        r = many(t["df"].adp.to_numpy(float), t["act"], t["wp"], t["pos"], lab.L[y], c.teams, c.rounds, np.array(c.ded), c.flex, c.sf, lab.need, lab.t0, lab.t1,
                 seeds + (0 if not isinstance(y, tuple) else y[1]) * 104729, slots, p["mode"], np.asarray(p["val"], float), np.asarray(p["bench_w"], float), p["look"], p["caps"], opp_sd, AGG, NOISE, plan, 1., reserve, lab.repl[y], jitter)
        d = pd.DataFrame(r[:, :3], columns=["weeks", "won", "final4"])
        d["season"] = y if not isinstance(y, tuple) else y[1]
        sp.append(r[:, 4:4 + c.teams].mean(0))
        out.append(d)
    x = pd.concat(out, ignore_index=True)
    x.attrs = {"sp": np.mean(sp, 0).tolist()}
    return x


proj = lambda t: .83 * t["df"].proj.to_numpy()  # noqa: E731
PROP = anchored(.5, proj, look=.5)
FLAT = np.ones(13)
PLANS = {
    "typical bidding": (FLAT, None),
    "half as aggressive": (FLAT * .5, None),
    "1.5x": (FLAT * 1.5, None),
    "2x": (FLAT * 2, None),
    "3x": (FLAT * 3, None),
    "save: nothing until week 5, then 2x": (np.r_[np.zeros(4), FLAT[4:] * 2], None),
    "save: nothing until week 8, then 3x": (np.r_[np.zeros(7), FLAT[7:] * 3], None),
    "2x but keep an even pace (money falls in a straight line to week 12)": (FLAT * 2, np.linspace(1000, 0, 13).clip(0)),
    "2x, half held back through week 7": (FLAT * 2, np.r_[np.full(7, 500.), np.zeros(6)]),
    "3x early (to week 5), 1x after": (np.r_[FLAT[:5] * 3, FLAT[5:]], None),
}


def show(res, base):
    b = res[base].groupby("season")[["won", "final4", "weeks"]].mean()
    rows = []
    for k, d in res.items():
        a = d.groupby("season")[["won", "final4", "weeks"]].mean()
        e = a - b
        rows.append([k, 100 * a.won.mean(), 100 * e.won.mean(), 100 * e.won.std() / np.sqrt(len(e)), 100 * a.final4.mean(), a.weeks.mean(), e.weeks.mean(), e.weeks.std() / np.sqrt(len(e))])
    print(pd.DataFrame(rows, columns=["policy", "win %", "vs base", "se", "final 4 %", "weeks survived", "vs base wks", "se wks"]).round(2).to_string(index=False))


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    if "--real" in sys.argv:
        lab, j = Lab("chopped", list(range(2018, 2026)), reps=30), 6.0
    else:
        lab, j = SynthLab("chopped", [2018, 2019, 2020, 2021, 2022], worlds=500, truth=truth_mix(.6)), 0.0
    r = {"current tool draft": go(lab, tool, jitter=j), "room's ADP": go(lab, adp_policy), "proposed draft": go(lab, PROP, jitter=j)}
    show(r, "current tool draft")
    sp = r["proposed draft"].attrs["sp"]
    print("opponents' cumulative spend by week (share of all money in league):", (np.cumsum(sp) / (12 * BUD)).round(2))
    res = {k: go(lab, PROP, *v, jitter=j) for k, v in PLANS.items()}
    show(res, "typical bidding")
