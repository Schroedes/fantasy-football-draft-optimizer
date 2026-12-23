"""Auction simulator for the P-Vegas format (12 teams, $200, 1QB 2RB 3WR 1TE 1FLEX + 5 bench).

Opponents: each bidder's limit = room price curve x shared surprise x personal taste x roster need x money left in the room.
Sale price is one dollar over the second-highest limit. Spreads are calibrated to real P-Vegas auctions, 2021-2026.
"""
from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd
from numba import njit, prange

import sim
from data import RES
from sim import h01, need_state, normal
from snake import Lab, SynthLab, consensus, engine_vor, replacement, truth_mix  # noqa: F401
from tables import CFG

# personal taste sd, room surprise sd, need multipliers (dedicated open, flex open, first bench tier, second bench tier)
CAL = {"taste": .13, "shock": .14, "need": [1.0, .97, .72, .50], "lift": 1.0}
KNOTS = np.array([1.5, 4, 10, 22, 37, 55])  # room-curve price levels at which the bidders' lift is fitted
if (RES / "auction_lift.json").exists():
    CAL["g"] = json.loads((RES / "auction_lift.json").read_text())
else:
    CAL["g"] = [1.0] * 6


def bidders_value(mk):
    """What opponents carry in their heads so that second-price sales come out on the real room's price curve."""
    return 1 + (mk - 1) * np.interp(np.log(mk), np.log(KNOTS), CAL["g"]) + .25


@njit(cache=True)
def auction_one(mkt, head, fair, pos, T, rounds, budget, ded, flex, seed, me, taste, shock, need, lift, order_noise,
                tilt, bench_cap, pace, shade, nom_mode, forced_price):
    """Returns rosters [T, rounds], price per player (0 = unsold), buyer per player. me < 0: everyone is an opponent."""
    N = len(mkt)
    ros = np.full((T, rounds + 2), -1, np.int64)
    cnt = np.zeros((T, 4), np.int64)
    fill = np.zeros(T, np.int64)
    money = np.full(T, float(budget))
    price = np.zeros(N)
    buyer = np.full(N, -1, np.int64)
    nstart = 0
    for q in range(4):
        nstart += ded[q]
    nstart += flex
    sold = 0
    srt = np.argsort(-mkt)
    ptr_turn = 0
    lim = np.zeros(T)
    while sold < T * rounds:
        # room inflation: discretionary dollars over the market value of what will still be bought
        cash, slots = 0.0, 0
        for t in range(T):
            cash += money[t]
            slots += rounds - fill[t]
        val, k = 0.0, 0
        for z in range(N):
            i = srt[z]
            if buyer[i] < 0:
                val += mkt[i] - 1
                k += 1
                if k >= slots:
                    break
        infl = max(.3, min(3.0, (cash - slots) / max(val, 1.0)))
        # nomination: whoever's turn it is, usually one of the more expensive names left
        while fill[ptr_turn % T] >= rounds:
            ptr_turn += 1
        nt = ptr_turn % T
        ptr_turn += 1
        best, bi = -1e18, -1
        seen = 0
        for z in range(N):
            i = srt[z]
            if buyer[i] >= 0:
                continue
            seen += 1
            if seen > 70:
                break
            u = -seen / order_noise + sim.gumbel(seed, 7000 + sold, i)
            if nt == me and nom_mode != 0:
                gap = fair[i] - mkt[i]
                u = (-gap if nom_mode == 1 else gap) + .15 * mkt[i]  # 1: pricey players I don't want; 2: my own targets
            if u > best:
                best, bi = u, i
        i = bi
        q = pos[i]
        for t in range(T):
            left = rounds - fill[t]
            if left <= 0 or cnt[t, q] >= (3 if q in (0, 3) else 8):
                lim[t] = 0.0
                continue
            must = 0
            for z in range(4):
                must += max(0, ded[z] - cnt[t, z])
            if must >= left and cnt[t, q] >= ded[q]:
                lim[t] = 0.0
                continue
            cap = money[t] - (left - 1)
            st = need_state(cnt[t], ded, flex, q)
            if t == me:
                f = fair[i]
                open_st = max(0, nstart - min(nstart, fill[t]))
                if st <= 1:
                    x = (f - 1) * infl
                    if tilt != 0:
                        x *= (max(f, 1.0) / 25.0) ** tilt
                    if pace > 0 and open_st > 0:
                        # my dollars per open starting spot against the room's
                        rs = 0.0
                        for z in range(T):
                            rs += max(0, nstart - min(nstart, fill[z]))
                        mine = (money[t] - left) / open_st
                        room = (cash - slots) / max(rs, 1.0)
                        x *= max(.6, min(2.0, mine / max(room, 1.0))) ** pace
                    v = 1 + x * shade
                else:
                    v = min(bench_cap, 1 + (f - 1) * infl * need[st])
                    if open_st == 0:  # starters done: spare money is worthless after the draft
                        v = max(v, min(f * 1.5, (money[t] - (left - 1)) / max(1.0, left / 2)))
            else:
                v = 1 + (head[i] - 1) * lift * infl * need[st] * np.exp(shock * normal(seed, 8000, i) + taste * normal(seed, 8001 + t, i))
                # an owner whose starters are set and who still has money bids it on the bench
                if left > 0 and money[t] / left > 12 and st >= 2:
                    v *= 1.4
            lim[t] = min(cap, v)
        a, b, ai = -1.0, -1.0, -1
        for t in range(T):
            x = lim[t] + 1e-6 * h01(seed, 9000 + sold, t)
            if x > a:
                b, a, ai = a, x, t
            elif x > b:
                b = x
        if ai < 0 or a <= 0:
            buyer[i] = 99  # nobody can use him
            continue
        p = max(1.0, np.floor(min(a, b + 1.0)))
        price[i], buyer[i] = p, ai
        money[ai] -= p
        ros[ai, fill[ai]] = i
        fill[ai] += 1
        cnt[ai, q] += 1
        sold += 1
    return ros, price, buyer, money


@njit(cache=True, parallel=True)
def run_auction(mkt, head, fair, act, wp, pos, L, T, rounds, budget, ded, flex, reg, med, seeds, mes, taste, shock, need, lift, order_noise, tilt, bench_cap,
                pace, shade, nom_mode, opp_sd, adds, margin, repl, perms, jitter, know):
    M = len(seeds)
    out = np.zeros((M, 8))
    for m in prange(M):
        me = mes[m]
        f = fair.copy()
        if jitter > 0:
            for i in range(len(f)):
                f[i] = 1 + (f[i] - 1) * np.exp(jitter * normal(seeds[m], 3000, i))
        ros, price, buyer, money = auction_one(mkt, head, f, pos, T, rounds, budget, ded, flex, seeds[m], me, taste, shock, need, lift, order_noise, tilt, bench_cap, pace, shade, nom_mode, 0)
        a2 = act
        if know > 0:  # the room's surprises are partly knowledge: players it overpays for really are better (0.42 = points elasticity of price)
            a2 = act.copy()
            for i in range(len(f)):
                a2[i] *= 1 + .42 * know * (np.exp(shock * normal(seeds[m], 8000, i)) - 1)
        S, na = sim.season(ros[:, :rounds], a2, wp, pos, L, T, ded, flex, 0, seeds[m], opp_sd, me, adds, margin, adds, margin, repl, 0)
        k = me if me >= 0 else 0
        P, C, Wn = sim.outcomes(S, T, reg, med, perms, seeds[m])
        out[m, 0], out[m, 1], out[m, 2], out[m, 3] = S[k, :reg + 3].mean(), P[k], C[k], Wn[k]
        mine = np.sort(price[ros[k, :rounds]])[::-1]
        out[m, 4], out[m, 5], out[m, 6], out[m, 7] = mine[0], mine[0] + mine[1], (mine <= 2).sum(), money[k]
    return out


@lru_cache
def room_model():
    from auction_prices import fit_curve, sales
    s = sales()
    return fit_curve(s[s.use])


def room_price(t):
    from auction_prices import predict
    from data import OFF
    p = predict(room_model(), t["df"].adp.to_numpy(float), np.array([OFF[q] for q in t["pos"]]))
    c = CFG["pvegas"]
    slots = c.teams * c.rounds
    top = np.sort(p)[::-1][:slots]
    return 1 + (p - 1) * (c.teams * 200 - slots) / (top - 1).sum()


def vor_dollars(points, t, c, depth="starters"):
    v = np.clip(points - replacement(points, t["pos"], c, depth)[t["pos"]], 0, None)
    slots = c.teams * c.rounds
    return 1 + v * (c.teams * 200 - slots) / np.sort(v)[::-1][:slots].sum()


class Auction:
    """Runs bidding policies on a Lab's (real or simulated) seasons."""

    def __init__(self, lab, reps=20, jitter=0.0, know=.2):
        self.lab, self.reps, self.jitter, self.know = lab, reps, jitter, know
        self.mkt, self.memo = {}, {}

    def run(self, policy):
        lab, c, out, memo = self.lab, self.lab.cfg, [], {}
        real = not isinstance(lab, SynthLab)
        reps = self.reps
        mes = np.tile(np.arange(c.teams), reps)
        seeds = np.repeat(np.arange(reps), c.teams) * 7919 + lab.seed0
        for y in lab.seasons:
            t = lab.tabs[y]
            s = t["season"]
            if s not in memo:
                memo[s] = policy(t, c)
                self.mkt[s] = room_price(t)
            p = {"tilt": 0.0, "bench": 2.0, "pace": .5, "shade": 1.0, "nom": 0, "me": True, **memo[s]}
            yy = 0 if real else y[1]
            r = run_auction(self.mkt[s], bidders_value(self.mkt[s]), np.asarray(p["fair"], float), t["act"], t["wp"], t["pos"], lab.L[y], c.teams, c.rounds, 200, np.array(c.ded), c.flex, c.po_start - 1, c.median,
                            seeds + yy * 104729, mes if p["me"] else np.full(len(mes), -1), CAL["taste"], CAL["shock"], np.array(CAL["need"]), CAL["lift"], 14.0, p["tilt"], p["bench"], p["pace"], p["shade"],
                            p["nom"], lab.opp_sd, lab.adds, lab.margin, lab.repl[y], lab.perms, self.jitter, self.know)
            d = pd.DataFrame(r, columns=["ppw", "playoff", "title", "wins", "top1", "top2", "cheap", "unspent"])
            d["season"] = y if real else y[1]
            out.append(d)
        return pd.concat(out, ignore_index=True)


def calibrate(fit=False):
    """Compare simulated all-opponent auctions with the six real ones on level, spread and shape."""
    from tables import build
    c = CFG["pvegas"]
    real = pd.read_csv(RES / "pvegas_sales.csv")
    rows, simrows, shapes = [], [], []
    for y in range(2021, 2027):
        t = build("pvegas", y)
        mk = room_price(t)
        for r in range(12 if fit else 60):
            ros, price, buyer, money = auction_one(mk, bidders_value(mk), mk, t["pos"], c.teams, c.rounds, 200, np.array(c.ded), c.flex, 31 * r + y, -1, CAL["taste"], CAL["shock"],
                                                   np.array(CAL["need"]), CAL["lift"], 14.0, 0., 2., .5, 1., 0, 0)
            b = price > 0
            simrows.append(pd.DataFrame({"mk": mk[b], "p": price[b], "pos": t["pos"][b]}))
            for k in range(c.teams):
                pr = np.sort(price[ros[k, :c.rounds]])[::-1]
                shapes.append([pr[0], pr[:2].sum(), pr[:5].sum(), (pr <= 2).sum(), money[k]])
        z = real[(real.y == y) & real.use]
        pos = dict(zip(t["df"].index, mk))
        rows.append(pd.DataFrame({"mk": z.pid.astype(str).map(pos).fillna(1.0), "p": z.price}))
    R, S = pd.concat(rows), pd.concat(simrows)
    if fit:  # nudge each knot toward the real mean, holding the rest
        e = [0, 2, 6, 15, 30, 45, 100]
        for k in range(6):
            r_, s_ = R.p[(R.mk > e[k]) & (R.mk <= e[k + 1])].mean() - 1, S.p[(S.mk > e[k]) & (S.mk <= e[k + 1])].mean() - 1
            CAL["g"][k] = float(np.clip(CAL["g"][k] * (r_ / max(s_, .05)) ** .7, .4, 4))
        return
    bins = [0, 2, 6, 15, 30, 45, 100]
    out = {}
    for nm, d in (("real", R), ("sim", S)):
        g = d.groupby(pd.cut(d.mk, bins), observed=True)
        out[nm + " n/yr"] = g.size() / (6 if nm == "real" else 360)
        out[nm + " mean"] = g.p.mean()
        out[nm + " sd"] = g.apply(lambda x: (x.p - x.mk).std())
    print(pd.DataFrame(out).round(1).to_string())
    rs = real[real.y != 2025].groupby(["y", "rid"]).amount.apply(lambda x: x.sort_values(ascending=False).to_numpy())
    print("team shape   top1  top2  top5  #<=$2 unspent")
    print("real        ", np.round([np.mean([a[0] for a in rs]), np.mean([a[:2].sum() for a in rs]), np.mean([a[:5].sum() for a in rs]), np.mean([(a <= 2).sum() for a in rs]), np.mean([200 - a.sum() for a in rs])], 1))
    print("simulated   ", np.round(np.mean(shapes, 0), 1))
    print("sd of top2 across teams: real", np.std([a[:2].sum() for a in rs]).round(1), "sim", np.std([s[1] for s in shapes]).round(1))


if __name__ == "__main__":
    for _ in range(12):
        calibrate(fit=True)
    (RES / "auction_lift.json").write_text(json.dumps(CAL["g"]))
    print("lift by price level", dict(zip(KNOTS.tolist(), np.round(CAL["g"], 2).tolist())))
    calibrate()
