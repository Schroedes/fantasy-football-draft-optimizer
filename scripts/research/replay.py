"""Nine-way replay of 2026: three drafts x three management styles, against what the other teams really did.

    python scripts/research/replay.py [pvegas boomers espn chopped] [--reps 60] [--steal .08]

Drafts        me = what I did | tool = follow the app's plan | new = proposed model
Management    me = my real adds, drops and lineup skill | tool = app's lineup rule and rest-of-season value | new = proposed
Rules
 * Every opponent keeps their real draft picks, moves and weekly score unless my changed draft took one of their players.
   Then they get a replacement (snake: calibrated drafter; auction: money goes to players I no longer bought), and their
   weekly score moves by the difference the swap makes to a projected-best lineup.
 * Auction: the winner's true limit is unknown. I assume it was the sale price plus an exponential extra averaging `steal` (8%).
 * Waivers for tool/new: up to two adds a week, only players nobody really held or claimed that week, chosen on information
   available before the week. So I never win a contested claim that I did not really win.
 * Nothing after week 15 exists yet: playoffs are simulated from regular-season strength (means pulled 35% to the league mean).
 * Kickers and defences are held at what I really scored.
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

import numpy as np
import pandas as pd

import sim
from data import OFF, RES, score, weekly_proj
from leagues import ME, draft, espn_draft, espn_league, espn_matchups, league, matchups, transactions
from ros_eval import app_level
from snake import TOOL_BENCH, CAPS, anchored, build, replacement, tool
from tables import CFG, SCORING

Y, LAST = 2026, 15
proj = lambda t: .83 * t["df"].proj.to_numpy()  # noqa: E731


class World:
    def __init__(self, key):
        self.key, self.cfg, self.me = key, CFG[key], ME[key]
        self.t = t = build(key, Y)
        self.idx = {p: i for i, p in enumerate(t["df"].index)}
        self.pos, self.act, self.wp = t["pos"], t["act"], t["wp"]
        if key == "espn":
            self.lg, self.mu, self.dr = espn_league(), espn_matchups(), espn_draft()
        else:
            self.lg, self.mu, self.dr = league(key, Y), matchups(key, Y), draft(key, Y)[1]
        self.last = min(self.lg.playoff_start - 1, LAST) if key != "chopped" else LAST
        self.rids = sorted(self.mu.rid.unique())
        self.real, self.pts, self.off, self.mid = {}, {}, {}, {}
        for r in self.mu[self.mu.week <= LAST].itertuples():
            self.real[r.rid, r.week - 1] = {self.idx[p] for p in r.players if p in self.idx}
            self.pts[r.rid, r.week - 1] = r.pts
            self.mid[r.rid, r.week - 1] = r.mid
            if r.rid == self.me:
                self.off[r.week - 1] = sum(self.act[self.idx[p], r.week - 1] for p in r.starters if p in self.idx)
        a = weekly_proj()
        a = a[a.season == Y]
        S = pd.DataFrame({"pid": a.pid, "week": a.week, "v": score(a, SCORING[key])}).pivot_table(index="pid", columns="week", values="v", aggfunc="max")
        self.S = S.reindex(index=t["df"].index, columns=range(1, 18)).fillna(0).to_numpy(float)
        A, P = app_level(t), sim.ros_level(t["wp"], t["df"].adp_pts.to_numpy() / 16)
        out2 = np.zeros_like(A, bool)
        out2[:, 1:] = (self.wp[:, 1:] == 0) & (self.wp[:, :-1] == 0)
        A = np.where(out2, 0, A)  # the app zeroes players listed out
        self.lev = {"tool": A, "new": .5 * A + .5 * P}
        self.rep = {k: np.stack([replacement(L[:, w] * 17, self.pos, self.cfg) / 17 for w in range(17)], 1) for k, L in self.lev.items()}
        self.flexrep = np.zeros((4, 17))
        for w in range(LAST):
            pool = np.zeros(len(self.pos))
            ow = list(set().union(*[self.real[r, w] for r in self.rids if (r, w) in self.real]))
            pool[ow] = self.S[ow, w]
            self.flexrep[:, w] = replacement(pool, self.pos, self.cfg)
        self.drafted = {r: [self.idx[p] for p in self.dr[self.dr.rid == r].pid if p in self.idx] for r in self.rids}
        self.size = len(self.drafted[self.me])
        self.bids = {}
        if key == "chopped":
            tx = transactions(key, Y)
            for r in tx[(tx.status == "complete") & (tx.type == "waiver")].itertuples():
                for p, rid in r.adds.items():
                    if p in self.idx:
                        self.bids.setdefault(self.idx[p], []).append((r.week, rid, r.bid or 0))

    # ---- lineups
    def pick(self, ros, w, how="new"):
        """Offence starters. new: highest S+E projections. tool: Sleeper only, flex by value over replacement."""
        v = self.wp[:, w] if how == "new" else self.S[:, w]
        c = self.cfg
        left = sorted((i for i in ros if v[i] > 0), key=lambda i: -v[i])
        ch = []
        for q in range(4):
            x = [i for i in left if self.pos[i] == q][:c.ded[q]]
            ch += x
        left = [i for i in left if i not in ch and self.pos[i] > 0]
        if how == "tool":
            left.sort(key=lambda i: -(v[i] - self.flexrep[self.pos[i], w]))
        return ch + left[:c.flex]

    @lru_cache(maxsize=200000)
    def auto(self, ros, w):
        return self.act[self.pick(ros, w), w].sum()

    # ---- drafts
    def snake(self, how, seed):
        if how == "me":
            return {r: set(v) for r, v in self.drafted.items()}
        t, c = self.t, self.cfg
        p = {"bench_w": TOOL_BENCH, "look": 0.0, "caps": CAPS, **(tool(t, c) if how == "tool" else anchored(.5, proj, look=.5)(t, c) if how == "new" else {"mode": 0, "val": t["df"].adp.to_numpy(float)})}
        t0, t1, need = sim.opponent_params()
        adp = t["df"].adp.to_numpy(float)
        val = np.array([v + 6.0 * sim.normal(seed, 3000, i) for i, v in enumerate(np.asarray(p["val"], float))])
        taken, ded = np.zeros(len(adp), bool), np.array(c.ded)
        cnt = {r: np.zeros(4, np.int64) for r in self.rids}
        out = {r: set() for r in self.rids}
        P = self.dr.sort_values("pick")
        P["i"] = P.pid.map(self.idx)
        mine = [q for q, r, i in zip(P.pick, P.rid, P.i) if r == self.me and i == i]
        for q, r, i in zip(P.pick, P.rid, P.i):
            if i != i:
                continue  # kicker, defence, or a name nobody projected
            i = int(i)
            if r == self.me and how == "avg":  # placebo: an average opponent sits in my chair
                i = sim.opp_pick(adp, self.pos, taken, cnt[r], ded, c.flex, t0, t1, need, seed, q)
            elif r == self.me:
                later = [m for m in mine if m > q]
                i = sim.my_pick(p["mode"], val, np.asarray(p["bench_w"], float), .85, adp, self.pos, taken, cnt[r], ded, c.flex, t0, t1, 0, q - 1, later[0] - 1 if later else q, p["look"], p["caps"], 1 + len(later))
            elif taken[i]:
                i = sim.opp_pick(adp, self.pos, taken, cnt[r], ded, c.flex, t0, t1, need, seed, q)
            taken[i] = True
            cnt[r][self.pos[i]] += 1
            out[r].add(i)
        return out

    def auction(self, how, seed, steal):
        if how == "me":
            return {r: set(v) for r, v in self.drafted.items()}
        from auction import CAL, room_price
        from exp_auction import POLICIES
        t, c, me = self.t, self.cfg, self.me
        pol = {"tilt": 0., "bench": 2., "pace": .5, "shade": 1., **POLICIES[{"tool": "current tool (bid to its adjusted $)", "new": "PROPOSED: blend, bid 10% under", "avg": "market: bid room price"}[how]](t, c)}
        rng = np.random.default_rng(seed)
        mk = room_price(t)
        fair = 1 + (pol["fair"] - 1) * np.exp(.06 * np.array([sim.normal(seed, 3000, i) for i in range(len(mk))]))
        ded, nst, R = np.array(c.ded), sum(c.ded) + c.flex, self.size
        P = self.dr.sort_values("pick")
        P["i"] = P.pid.map(self.idx)
        out = {r: set() for r in self.rids}
        cnt = np.zeros(4, np.int64)
        money, spent, left_all = 200.0, 0.0, len(P)
        gone, owed = set(), []  # owed: opponents who lost a player and his price
        freed = []  # players I really bought and now do not
        remaining = [int(i) for i in P.i if i == i]
        for r, i, price in zip(P.rid, P.i, P.amount):
            left_all -= 1
            if i != i:
                spent += price
                continue
            i, n = int(i), len(out[me])
            remaining.remove(i)
            cash = c.teams * 200 - spent
            infl = max(.3, min(3., (cash - left_all - 1) / max(sum(mk[j] - 1 for j in remaining) + mk[i] - 1, 1.)))
            q, lim = self.pos[i], 0.0
            must = int(np.maximum(0, ded - cnt).sum())
            if n < R and cnt[q] < (3 if q in (0, 3) else 8) and not (must >= R - n and cnt[q] >= ded[q]):
                st, opn = sim.need_state(cnt, ded, c.flex, q), max(0, nst - n)
                if st <= 1:
                    x = (fair[i] - 1) * infl
                    rs = max(1, c.teams * nst - (len(P) - left_all - 1))
                    x *= max(.6, min(2., ((money - (R - n)) / max(opn, 1)) / max((cash - left_all) / rs, 1.))) ** pol["pace"]
                    lim = 1 + x * pol["shade"]
                else:
                    lim = min(pol["bench"], 1 + (fair[i] - 1) * infl * CAL["need"][st])
                    if opn == 0:
                        lim = max(lim, min(fair[i] * 1.5, (money - (R - n - 1)) / max(1., (R - n) / 2)))
                lim = min(lim, money - (R - n - 1))
            if r == me:  # the runner-up stopped a dollar below what I paid
                win, pay, back = lim >= price, price, None
            else:
                wtp = price * (1 + rng.exponential(steal))
                win, pay, back = lim > wtp, min(np.floor(wtp) + 1, 200), r
            if win:
                out[me].add(i)
                cnt[q] += 1
                money -= pay
                spent += pay
                if back is not None:
                    owed.append([back, price, q])
            else:
                spent += price
                if r == me:
                    freed.append((price, i))
                else:
                    out[r].add(i)
        # opponents who lost someone buy what I left behind, best against dearest, then the cheapest leftovers
        owed.sort(key=lambda z: -z[1])
        freed.sort(reverse=True)
        gone = set().union(*out.values()) | {i for _, i in freed}
        spare = [i for i in range(len(mk)) if i not in gone and self.wp[i, 0] > 0]  # undrafted and already ruled out for week 1 = known injury
        for r, _, q in owed:
            if freed:
                out[r].add(freed.pop(0)[1])
            else:
                out[r].add(spare.pop(next((k for k, i in enumerate(spare) if self.pos[i] == q), 0)))
        for _, i in freed:
            pass  # nobody had the money or the spot: he starts the season as a free agent
        while len(out[me]) < R:
            need = [q for q in range(4) if cnt[q] < ded[q]]
            k = next(k for k, i in enumerate(spare) if (not need or self.pos[i] in need) and cnt[self.pos[i]] < CAPS[self.pos[i]])
            i = spare.pop(k)
            out[me].add(i)
            cnt[self.pos[i]] += 1
        return out

    # ---- season
    def manage(self, own, how, sample=False):
        me, c = self.me, self.cfg
        chop = self.key == "chopped"
        gained = {r: frozenset(own[r] - set(self.drafted[r])) for r in self.rids if r != me}
        mine, same = set(own[me]), own[me] == set(self.drafted[me])
        held = {}  # my waiver claims beat the real owner only if nobody really held him, so opponents only lose drafted players
        for r, g in gained.items():
            for i in g:
                held[i] = r
        W = np.full((LAST, len(self.rids)), np.nan)
        alive, cut, money, adds, released = set(self.rids), None, 1000.0, 0, set()
        for w in range(LAST):
            opp = {}
            if how == "me" and same and (w < 8 or not chop):  # before the others, who may have claimed someone I just dropped
                mine = set(self.real.get((me, w), mine))
            for r in self.rids:
                if r == me or r not in alive or (r, w) not in self.real:
                    continue
                opp[r] = frozenset(i for i in self.real[r, w] if held.get(i, r) == r and i not in mine) | (gained[r] - mine)
            if how == "me" and same:
                pass
            else:
                taken = set().union(*opp.values()) if opp else set()
                L = self.lev["tool" if how == "tool" else "new"][:, w]
                rp = self.rep["tool" if how == "tool" else "new"][:, w]
                V = L - rp[self.pos]
                if how == "me" and w > 0 and (me, w) in self.real and (me, w - 1) in self.real:
                    new = self.real[me, w] - self.real[me, w - 1]
                    mine -= self.real[me, w - 1] - self.real[me, w]
                    for i in new:
                        if i not in taken and i not in mine:
                            mine.add(i)
                            adds += 1
                    while len(mine) > self.size + 1:
                        mine.discard(self.worst(mine, V, None))
                elif how != "me" and w > 0:
                    for _ in range(4 if chop else 2):
                        ok = [i for i in range(len(V)) if i not in taken and i not in mine and self.wp[i, w] > 0]
                        if not ok:
                            break
                        have = np.bincount([self.pos[i] for i in mine if self.wp[i, w] > 0], minlength=4)
                        hole = [q for q in range(4) if have[q] < c.ded[q]]
                        if hole:
                            b = max((i for i in ok if self.pos[i] in hole), key=lambda i: self.wp[i, w], default=None)
                        else:
                            b = max(ok, key=lambda i: V[i])
                        if b is None:
                            break
                        d = self.worst(mine, V, self.pos[b])
                        if not hole and (V[b] - V[d]) * (17 - w) < 5:
                            break
                        if chop:
                            price = max([x for wk, rid, x in self.bids.get(b, []) if rid != me and abs(wk - w) <= 1] or [0])
                            if price == 0 and b in released:  # freed on a different week than in reality: never free, charge his best real bid or a stiff typical one
                                price = max([x for _, rid, x in self.bids.get(b, []) if rid != me] + [26. * max(0., V[b])])
                            k0 = sum(sorted((L[i] for i in mine), reverse=True)[:8])
                            k1 = sum(sorted([L[i] for i in mine] + [L[b]], reverse=True)[:8])
                            bid = min(money, 13. * (1.0 if how == "tool" else 1.5) * max(0., k1 - k0)) if price > 0 else 0.
                            if bid < price or (price > 0 and bid <= price):
                                taken.add(b)
                                continue
                            money -= bid
                        mine.discard(d)
                        mine.add(b)
                        adds += 1
                    while len(mine) < self.size:
                        ok = [i for i in range(len(V)) if i not in taken and i not in mine]
                        mine.add(max(ok, key=lambda i: V[i]))
                opp = {r: frozenset(x - mine) for r, x in opp.items()}
            # scores
            for k, r in enumerate(self.rids):
                if r == me or r not in alive or (r, w) not in self.real:
                    continue
                base = self.pts[r, w]
                real = frozenset(self.real[r, w])
                W[w, k] = base if opp[r] == real else base + self.auto(opp[r], w) - self.auto(real, w)
            if me in alive:
                realpts, realoff = self.pts.get((me, w)), self.off.get(w, 0)
                real = frozenset(self.real.get((me, w), ()))
                alive_real = realpts is not None and len(real) > 5 and (not chop or w < 8)
                const = (realpts - realoff) if alive_real else 0.0
                if how == "me" and same and alive_real:
                    s = realpts
                elif how == "me":  # my usual lineup skill: the same gain or loss against the projected-best lineup as that week
                    s = self.auto(frozenset(mine), w) + (realoff - self.auto(real, w) if alive_real else 0.0) + const
                else:
                    s = self.act[self.pick(mine, w, how), w].sum() + const
                W[w, self.rids.index(me)] = s
            if chop:
                live = [k for k, r in enumerate(self.rids) if r in alive and np.isfinite(W[w, k])]
                if len(live) > 1:
                    x = min(live, key=lambda k: W[w, k])
                    alive.discard(self.rids[x])
                    released |= opp.get(self.rids[x], frozenset())
                    if self.rids[x] == me:
                        cut = w + 1
                        break
                if alive == {me} or len(live) == 1:
                    break
        return W, cut, adds, money

    def worst(self, mine, V, q):
        """Lowest value player I can drop without uncovering a starting position."""
        n = np.bincount([self.pos[i] for i in mine], minlength=4)
        ok = [i for i in mine if n[self.pos[i]] > self.cfg.ded[self.pos[i]] or self.pos[i] == q] or list(mine)
        return min(ok, key=lambda i: V[i])

    def odds(self, W, seed, n=60):
        """Wins with my real schedule; playoff and title share over random schedules, playoffs from shrunk strength."""
        W = W[:self.last]
        T, me = W.shape[1], self.rids.index(self.me)
        rng = np.random.default_rng(seed)
        med = (np.argsort(np.argsort(W, 1), 1) >= T / 2).sum(0) if self.cfg.median else np.zeros(T)
        real = sum(W[w, me] > W[w, self.rids.index(o)] for w in range(self.last) for o in self.rids if o != self.me and self.mid[o, w] == self.mid[self.me, w])
        m, s = W.mean(0), W.std(0, ddof=1).mean()
        mu = m.mean() + .65 * (m - m.mean())
        po = ti = xw = 0.0
        for _ in range(n):
            win = med.astype(float).copy()
            for w in range(self.last):
                p = rng.permutation(T)
                a, b = p[::2], p[1::2]
                g = W[w, a] > W[w, b]
                win[a] += g
                win[b] += ~g
            xw += win[me]
            sd = list(np.argsort(-(win + W.sum(0) / 1e5))[:6])
            if me in sd:
                po += 1
                for _ in range(8):
                    f = lambda a, b: a if rng.normal(mu[a], s) > rng.normal(mu[b], s) else b  # noqa: E731
                    q = sorted([f(sd[2], sd[5]), f(sd[3], sd[4])], key=sd.index)
                    ti += f(f(sd[0], q[1]), f(sd[1], q[0])) == me
        return m[me], real + med[me], xw / n, po / n, ti / n / 8


def job(a):
    key, dr, seeds, steal = a
    w = World(key)
    rows, names = [], {}
    for s in seeds:
        own = w.auction(dr, s, steal) if key == "pvegas" else w.snake(dr, s)
        for i in own[w.me]:
            names[i] = names.get(i, 0) + 1
        for mg in ("me", "tool", "new"):
            W, cut, adds, money = w.manage(own, mg)
            o = {"league": key, "draft": dr, "manage": mg, "seed": s, "adds": adds}
            if key == "chopped":
                k = w.rids.index(w.me)
                o.update(ppw=np.nanmean(W[:, k]), weeks=(cut or 13) - (1 if cut else 0), title=float(cut is None))
            else:
                o["ppw"], o["wins"], o["xwins"], o["playoff"], o["title"] = w.odds(W, s, n=60 if dr != "me" else 400)
            rows.append(o)
    nm = w.t["df"].name.to_list()
    return pd.DataFrame(rows), (key, dr, [(nm[i], round(v / len(seeds), 2)) for i, v in sorted(names.items(), key=lambda z: -z[1])][:22])


if __name__ == "__main__":
    a = sys.argv[1:]
    reps = int(a[a.index("--reps") + 1]) if "--reps" in a else 60
    steal = float(a[a.index("--steal") + 1]) if "--steal" in a else .08
    keys = [k for k in a if k in CFG] or ["pvegas", "boomers", "espn", "chopped"]
    DRAFTS = ("me", "tool", "new") + (("avg",) if "--placebo" in a else ())
    jobs = [(k, d, range(s, min(s + 20, reps)), steal) for k in keys for d in DRAFTS for s in (range(0, reps, 20) if d != "me" else [0])]
    jobs = [(k, d, [0] if d == "me" else list(s), st) for k, d, s, st in jobs]
    with ProcessPoolExecutor(6) as ex:
        out = list(ex.map(job, jobs))
    d = pd.concat([o[0] for o in out])
    d.to_csv(RES / f"replay_2026{'' if steal == .08 else f'_steal{steal}'}{'_placebo' if '--placebo' in a else ''}.csv", index=False)
    pd.set_option("display.width", 200)
    for k in keys:
        g = d[d.league == k].groupby(["draft", "manage"], sort=False).mean(numeric_only=True).drop(columns="seed")
        sd = d[d.league == k].groupby(["draft", "manage"], sort=False).ppw.std().fillna(0)
        print(f"\n== {k}")
        print(g.assign(ppw_sd=sd).round(2).to_string())
    seen = set()
    for _, (k, dr, nm) in out:
        if (k, dr) not in seen and dr != "me":
            seen.add((k, dr))
            print(f"\n{k} {dr}: " + ", ".join(f"{n} {v:.0%}" for n, v in nm))
