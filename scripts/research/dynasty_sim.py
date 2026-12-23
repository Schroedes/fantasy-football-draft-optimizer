"""Whole dynasties: one real seat follows a trade plan for several years. Does it win more titles, and when?

    python scripts/research/dynasty_sim.py [leagues per start year]

Start from real week-1 rosters of a real league in year Y. Every later preseason all teams hold a rookie draft (worst team first, best market
rank left, dropping the cheapest player). The tested seat then makes a few one-for-one trades in which the partner always gets the player the
market ranks at least as high. Weekly lineups use weekly projections; only scoring sees results. Everyone else just holds, which is the baseline.
"""
import gzip
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

import numpy as np
import pandas as pd

import crawl
import sim
import tables
from data import CACHE, OFF, players
from dynasty import panel
from snake import replacement
from tables import CFG, Cfg

MIN = {0: 2, 1: 3, 2: 4, 3: 1}  # nobody trades himself below this many at a position
LAST = 2026


def shape(slots):
    s = [x for x in slots.split(",") if x not in ("BN", "IR", "TAXI", "K", "DEF")]
    ded = tuple(s.count(p) for p in OFF)
    flex = sum(x in ("FLEX", "REC_FLEX", "WRRB_FLEX") for x in s)
    return Cfg("x", 12, ded, flex, s.count("SUPER_FLEX"), 15, 15, False, True) if ded[0] == 1 and s.count("SUPER_FLEX") == 1 else None


@lru_cache
def leagues():
    out = []
    for f in sorted(crawl.DYN.glob("*.json.gz")):
        o = json.loads(gzip.decompress(f.read_bytes()))
        if o["league"]["season"] >= 2021 and len(o["week1"]) == 12 and all(len(m["players"]) >= 15 for m in o["week1"]) and shape(o["league"]["slots"]):
            out.append(o)
    return out


@lru_cache
def year(y, key="dynasty"):
    """Everything known before season y (values, indexed by player) and the season itself."""
    t = tables.build(key, y)
    p = panel(key)
    p = p[p.season == y].set_index("pid")
    # one shared index: ranked players plus everybody with a season table row
    ids = list(p.index) + [i for i in t["df"].index if i not in p.index]
    n, k = len(ids), len(p)
    row = {i: j for j, i in enumerate(t["df"].index)}
    act, wp, pts = np.zeros((n, 17)), np.zeros((n, 17)), np.zeros(n)
    for j, i in enumerate(ids):
        if i in row:
            act[j], wp[j], pts[j] = t["act"][row[i]], t["wp"][row[i]], t["df"].adp_pts.to_numpy()[row[i]]
    pos = np.array([OFF.index(x) for x in players().pos.reindex(ids)], np.int64)
    lg = {c: np.concatenate([np.log(p[c].to_numpy(float) + 5), np.full(n - k, np.log(605.0))]) for c in ("market", "redraft", "app", "app_honest", "app_none")}
    age = np.concatenate([p.age.fillna(26).to_numpy(), np.full(n - k, 26.0)])
    rookies = [i for i in p.index[p.rookie.to_numpy(bool)]]
    c = CFG[key]
    return {"ids": ids, "ix": {i: j for j, i in enumerate(ids)}, "act": act, "wp": wp, "pos": pos, "lg": lg, "age": age, "rookies": rookies, "L": sim.ros_level(wp, pts / 16.0),
            "repl": replacement(pts, pos, c) / 16.0}


# a plan scores players (higher = keep or buy); years_left lets a plan change its mind near the end
POLICIES = {
    "hold": None,
    "win now (this year's ranks)": lambda t, n: -t["lg"]["redraft"],
    "app": lambda t, n: -t["lg"]["app"],
    "app, age curve from earlier years only": lambda t, n: -t["lg"]["app_honest"],
    "app, age ignored": lambda t, n: -t["lg"]["app_none"],
    "half market, half app": lambda t, n: -t["lg"]["app_honest"] - t["lg"]["market"],
    "app plus a push for youth": lambda t, n: -t["lg"]["app_honest"] - .05 * t["age"],
    "half market, half this year": lambda t, n: -t["lg"]["redraft"] - t["lg"]["market"],
    "youth": lambda t, n: -t["age"],
    "youth, then win now": lambda t, n: -t["age"] if n == 0 else -t["lg"]["redraft"],
    "youth 2 years, then win now": lambda t, n: -t["age"] if n < 2 else -t["lg"]["redraft"],
    "veterans": lambda t, n: t["age"],
    "random": lambda t, n: np.random.default_rng(len(t["ids"]) * 31 + n).random(len(t["ids"])),
}


# plan -> (which player score guides it, +1 = sell next year's picks for players, -1 = buy next year's picks with players)
PICKS = {"sell next year's picks": ("app_honest", 1), "buy next year's picks": ("app_honest", -1)}
POLICIES |= {k: None for k in PICKS}
PRICE = {0: 63.0, 1: 135.0}  # market rank of the player one next-year 1st or 2nd bought in real trades (dynasty_picks.py)


def pick_trade(ros, me, score, t, way, rd, seed, willing=1.0, premium=0.0, slack=.10):
    """One pick for one player at the usual price, or `premium` worse for me. Only a share `willing` of players is on offer. Returns the partner's seat, or None."""
    m, pos, price = t["lg"]["market"], t["pos"], np.log(PRICE[rd] + 5) + way * premium
    open_ = np.random.default_rng(seed).random(len(m)) < willing
    cnt = [np.bincount(pos[r], minlength=4) for r in ros]
    if way > 0:
        c = [(score[b], b, q) for q, r in enumerate(ros) if q != me for b in r if open_[b] and price <= m[b] <= price + slack and cnt[q][pos[b]] > MIN[pos[b]]]
        if c:
            _, b, q = max(c)
            ros[q].remove(b), ros[me].append(b)
            return q
    else:
        c = [(score[b], b) for b in ros[me] if price - slack - .15 <= m[b] <= price and cnt[me][pos[b]] > MIN[pos[b]]]
        if c:
            _, b = min(c)
            q = int(np.random.default_rng(seed).choice([x for x in range(12) if x != me]))
            ros[me].remove(b), ros[q].append(b)
            return q
    return None


def trade(ros, me, score, t, k, premium=0.0, willing=1.0, seed=0, slack=.10):
    """k best swaps for `me`. The partner receives a player the market ranks at least `premium` higher (in log rank; .1 is about 10% fewer players
    ranked above), and considers only a random share `willing` of all possible swaps."""
    rng = np.random.default_rng(seed)
    m, pos = t["lg"]["market"], t["pos"]
    say = rng.random((len(m), len(m))) < willing if willing < 1 else None
    for _ in range(k):
        cnt = [np.bincount(pos[r], minlength=4) for r in ros]
        best = (1e-9, None)
        for a in ros[me]:
            if m[a] > np.log(255):  # end of the bench: nobody trades for it
                continue
            for q, r in enumerate(ros):
                if q == me:
                    continue
                b = np.asarray(r)
                g = score[b] - score[a]
                ok = (m[b] >= m[a] + premium) & (m[b] <= m[a] + premium + slack) & (g > best[0])
                if say is not None:
                    ok &= say[a, b]
                for j in np.flatnonzero(ok):
                    x, pa, pb = b[j], pos[a], pos[b[j]]
                    if pa != pb and (cnt[me][pa] - 1 < MIN[pa] or cnt[q][pb] - 1 < MIN[pb]):
                        continue
                    if g[j] > best[0]:
                        best = (g[j], (a, q, x))
        if best[1] is None:
            break
        a, q, x = best[1]
        ros[me][ros[me].index(a)], ros[q][ros[q].index(x)] = x, a


def one(job):
    """One league start: every policy, every seat -> title chance and points by year."""
    n, o, trades, key, seats, premium, willing, only = job
    c, y0, out = shape(o["league"]["slots"]), o["league"]["season"], []
    start = [[str(p) for p in m["players"]] for m in sorted(o["week1"], key=lambda m: m["rid"])]
    for name, f in POLICIES.items():
        if only and name not in only:
            continue
        for me in (seats if name != "hold" else [0]):  # holding is the same world for every seat
            owe = {}  # (seat, round) -> who drafts there next time
            names, rank = [list(r) for r in start], None
            for y in range(y0, LAST + 1):
                t = year(y, key)
                ros = [[t["ix"][p] for p in r if p in t["ix"]] for r in names]
                m = t["lg"]["market"]
                if y > y0:  # rookie draft: four rounds, worst finisher first
                    owned = {p for r in ros for p in r}
                    left = [t["ix"][i] for i in t["rookies"] if t["ix"][i] not in owned]
                    for g, p in enumerate(left[:48]):
                        q = rank[g % 12]
                        ros[owe.get((q, g // 12), q)].append(p)
                    owe = {}
                size = min(30, max(len(r) for r in start))
                ros = [sorted(r, key=lambda i: m[i])[:size] for r in ros]
                if f is not None:
                    trade(ros, me, f(t, y - y0), t, trades, premium, willing, 101 * n + 13 * y + me)
                if name in PICKS and y < LAST:
                    guide, way = PICKS[name]
                    for rd in PRICE:
                        q = pick_trade(ros, me, -t["lg"][guide], t, way, rd, 1009 * n + 17 * y + 5 * me + rd, willing, premium)
                        if q is not None:
                            owe[(me, rd) if way > 0 else (q, rd)] = q if way > 0 else me
                    ros = [sorted(r, key=lambda i: m[i])[:size] for r in ros]
                if y == y0 and name == "hold":  # this year's ranks, before any trade: how good does each team look?
                    now = [np.sort(np.exp(-t["lg"]["redraft"][r]))[::-1][:10].sum() for r in ros]
                    look = np.argsort(np.argsort(-np.array(now)))
                R = np.full((12, size), -1, np.int64)
                for q, r in enumerate(ros):
                    R[q, :len(r)] = r
                S, _ = sim.season(R, t["act"], t["wp"], t["pos"], t["L"], 12, np.array(c.ded), c.flex, c.sf, 7919 * n + y, 2.5, -1, 1, 1.0, 1, 1.0, t["repl"], 0)  # -1: the tested seat sees projections with the same error as everybody
                P, C, _ = sim.outcomes(S, 12, 11 if y == 2026 else 14, False, 60, n + y)  # 2026: 15 weeks played, so three playoff weeks need a shorter regular season
                rank = list(np.argsort(S[:, :14].sum(1)))
                wealth = [np.exp(-t["lg"]["market"][r]).sum() for r in ros]
                for q in (range(12) if name == 'hold' else [me]):
                    out.append((n, y0, y - y0, y, name, q, C[q], P[q], S[q, :15].mean(), wealth[q] / np.mean(wealth), int(look[q])))
                names = [[t["ids"][i] for i in r] for r in ros]
    return out


COLS = ["league", "start", "h", "season", "policy", "seat", "title", "playoff", "ppw", "wealth", "strength"]


def run(per_year=36, trades=3, key="dynasty", starts=range(2021, 2027), seats=(0, 3, 6, 9), premium=0.0, willing=1.0, only=None, seed=3):
    rng, jobs = np.random.default_rng(seed), []
    for y in starts:
        z = [o for o in leagues() if o["league"]["season"] == y]
        jobs += [z[i] for i in rng.permutation(len(z))[:per_year]]
    for y in range(2021, 2027):
        year(y, key)
    with ProcessPoolExecutor(6) as ex:
        r = [x for z in ex.map(one, [(n, o, trades, key, seats, premium, willing, only) for n, o in enumerate(jobs)], chunksize=2) for x in z]
    return pd.DataFrame(r, columns=COLS)


def show(d, title="title", scale=100, digits=1):
    """Gain over holding, by years since the plan began. Standard errors treat a real season as one observation."""
    w = d.pivot_table(index=["league", "season", "h", "seat"], columns="policy", values=title)
    w = w.dropna()
    g = w.sub(w["hold"], axis=0).drop(columns="hold") * scale
    f = lambda s: f"{s.mean():+.{digits}f} ±{s.std() / max(1, len(s)) ** .5:.{digits}f} ({(s > 0).sum()}/{len(s)})"  # noqa: E731
    t = {}
    for lab, k in (("year 1", [0]), ("year 2", [1]), ("year 3", [2]), ("years 4-6", [3, 4, 5]), ("all years", range(6))):
        x = g[g.index.get_level_values("h").isin(k)].groupby("season").mean()
        t[lab] = {p: f(x[p]) for p in x}
    return pd.DataFrame(t).reindex([p for p in POLICIES if p != "hold"]).dropna(how="all")


MAIN = ("hold", "app", "app, age curve from earlier years only", "win now (this year's ranks)", "youth", "youth 2 years, then win now", "sell next year's picks", "buy next year's picks", "random")

if __name__ == "__main__":
    pd.set_option("display.width", 230)
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    print("points of title chance gained over holding; one tenth of all possible trades are open to me")
    for prem in (0.0, .15, .3):
        d = run(per, only=MAIN, willing=.1, premium=prem)
        print(f"\n## partners get {prem:.0%} more than market price ({d.league.nunique()} league-seasons as starting points, holding wins {100 * d[d.policy == 'hold'].title.mean():.1f}%)")
        print(show(d).to_string(), flush=True)
        if prem == .15:
            d.to_parquet(CACHE / "dynasty_sim.parquet")
            keep = d
    d = keep
    print("\nroster's market value against holding, % of an average roster"), print(show(d, "wealth").to_string())
    for lab, x in (("teams that look top 4 at the start", d[d.strength < 4]), ("middle 4", d[d.strength.between(4, 7)]), ("bottom 4", d[d.strength > 7]), ("seasons 2021-23", d[d.season <= 2023]),
                   ("seasons 2024-26", d[d.season >= 2024]), ("without 2023, whose projections were rebuilt", d[d.season != 2023]), ("half PPR", run(per, only=MAIN, willing=.1, premium=.15, key="dynasty_half")),
                   ("other random draws and leagues", run(per, only=MAIN, willing=.1, premium=.15, seed=11))):
        print(f"\n## {lab}, 15% more than market price (holding wins {100 * x[x.policy == 'hold'].title.mean():.1f}%)"), print(show(x).to_string(), flush=True)
