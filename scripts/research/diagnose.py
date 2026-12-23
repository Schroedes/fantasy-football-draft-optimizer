"""Phase 2: where did 2026 points and wins come from? Usage: python scripts/research/diagnose.py [season]

Ladder for each team, all using the SAME auto-manager (start the highest projected players):
  A draft      drafted roster frozen all year (dynasty: week-1 roster)
  B +trades    A plus trades only
  C +waivers   the real weekly roster
  D actual     what the manager really started
draft = A, trades = B-A, waivers = C-B, lineups = D-C; each is then compared with the median team.
Points become wins with the league's own slope of expected (all-play) wins on points for.
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from data import RES, players
from leagues import ME, best_lineup, draft, espn_draft, espn_league, espn_matchups, espn_trades, league, matchups, points_table, proj_for, transactions

LAST = {2026: 15}


def load(name, season=2026):
    if name == "espn":
        lg, mu, dr = espn_league(), espn_matchups(), espn_draft()
        trades = espn_trades()
    else:
        lg, mu = league(name, season), matchups(name, season)
        dr = draft(name, season)[1]
        t = transactions(name, season)
        t = t[(t.type == "trade") & (t.status == "complete")] if len(t) else t
        trades = [{"week": r.week, "adds": r.adds} for r in t.itertuples()]
    return lg, mu, dr, trades


def auto(roster, w, P, A, pos, starters):
    pr = {p: P[w].get(p, 0.0) for p in roster}
    _, ch = best_lineup({p: v for p, v in pr.items() if v > 0}, pos, starters)
    return sum(A[w].get(p, 0.0) for p in ch)


def ladder(name, season=2026):
    lg, mu, dr, trades = load(name, season)
    pos = players().pos.to_dict()
    P, A = proj_for(lg), points_table(lg.scoring, season)
    if name == "espn":  # use ESPN's own applied points wherever it reports them
        A = A.copy()
        for r in mu.itertuples():
            for p, v in r.pp.items():
                if p in A.index:
                    A.loc[p, r.week] = v
    last = min(lg.playoff_start - 1, LAST.get(season, 18))
    reg = mu[mu.week <= last]
    dyn = len(dr) < lg.n * 9 or name in ("gdk", "roomtemp") and season > 2024
    rows = []
    for rid in sorted(reg.rid.unique()):
        me = reg[reg.rid == rid].set_index("week")
        base = list(me.players.get(1, [])) if dyn else [p for p in dr[dr.rid == rid].pid if p]
        cur, tot = set(base), np.zeros(5)
        for w in range(1, last + 1):
            for t in trades:
                if t["week"] == w:
                    for p, to in t["adds"].items():
                        if to == rid:
                            cur.add(p)
                        else:
                            cur.discard(p)
            if w not in me.index:
                continue
            real = [p for p in me.players[w] if p]
            hind, _ = best_lineup({p: A[w].get(p, 0.0) for p in real}, pos, lg.starters)
            tot += [auto(base, w, P, A, pos, lg.starters), auto(cur, w, P, A, pos, lg.starters), auto(real, w, P, A, pos, lg.starters), me.pts[w], hind]
        rows.append([rid, lg.users.get(rid), *tot])
    d = pd.DataFrame(rows, columns=["rid", "team", "A", "B", "C", "PF", "MaxPF"]).set_index("rid")
    d["draft"], d["trades"], d["waivers"], d["lineups"] = d.A, d.B - d.A, d.C - d.B, d.PF - d.C
    return lg, reg, d


def record(reg, median):
    W = reg.pivot_table(index="week", columns="rid", values="pts")
    act = pd.Series(0.0, index=W.columns)
    for _, g in reg.groupby(["week", "mid"]):
        if len(g) == 2:
            a, b = g.itertuples()
            act[a.rid] += (a.pts > b.pts) + .5 * (a.pts == b.pts)
            act[b.rid] += (b.pts > a.pts) + .5 * (a.pts == b.pts)
    rk = W.rank(axis=1)
    n = W.shape[1]
    allplay = ((rk - 1) / (n - 1)).sum()
    med = (rk > n / 2).sum().astype(float) if median else pd.Series(0.0, index=W.columns)
    return W, act, allplay, med


def luck_sim(W, act, med, rid, po, sims=4000, seed=1):
    """Shuffle who played whom each week, keep every score. Returns my win distribution and playoff share."""
    rng = np.random.default_rng(seed)
    X = W.to_numpy()
    n, k = X.shape[1], list(W.columns).index(rid)
    wins = np.zeros((sims, n))
    for w in range(X.shape[0]):
        perm = np.argsort(rng.random((sims, n)), axis=1)
        a, b = perm[:, ::2], perm[:, 1::2]
        aw = X[w][a] > X[w][b]
        np.put_along_axis(wins, a, np.take_along_axis(wins, a, 1) + aw, 1)
        np.put_along_axis(wins, b, np.take_along_axis(wins, b, 1) + ~aw, 1)
    tot = wins + med.to_numpy()
    key = tot + X.sum(0) / 1e5
    seed_ = (key > key[:, [k]]).sum(1) + 1
    real = act[rid]
    return wins[:, k].mean(), np.percentile(wins[:, k], [10, 90]), (wins[:, k] <= real).mean(), (seed_ <= po).mean(), (seed_ == 1).mean()


def title_odds(W, po_teams, my, sims=20000, seed=2, sd_scale=1.0):
    """Fresh playoffs between teams of the strengths shown in the regular season (means shrunk 35% to the league mean)."""
    rng = np.random.default_rng(seed)
    m, s = W.mean(), W.std()
    mu = (m.mean() + .65 * (m - m.mean())).to_numpy()
    sd = np.full(len(mu), s.mean()) * sd_scale
    cols = list(W.columns)
    seeds = [cols.index(t) for t in po_teams]
    win = np.zeros(len(cols))
    for _ in range(sims):
        g = lambda a, b: a if rng.normal(mu[a], sd[a]) > rng.normal(mu[b], sd[b]) else b
        q = [g(seeds[2], seeds[5]), g(seeds[3], seeds[4])]
        r = sorted(q, key=seeds.index)
        f = [g(seeds[0], r[1]), g(seeds[1], r[0])]
        win[g(*f)] += 1
    return win[cols.index(my)] / sims


def main(season=2026):
    out = []
    comps = ["draft", "trades", "waivers", "lineups"]
    for name in ("pvegas", "boomers", "espn", "gdk", "roomtemp"):
        lg, reg, d = ladder(name, season)
        W, act, ap, med = record(reg, lg.median)
        me = ME[name]
        slope = np.polyfit(d.PF, ap + med, 1)[0]
        dev = d[comps] - d[comps].median()  # median: one abandoned team would distort a mean
        rk = d[comps].rank(ascending=False).astype(int)
        key = (act + med) + d.PF / 1e5
        seeds = list(key.sort_values(ascending=False).index)
        exp, ci, pct, po, s1 = luck_sim(W, act, med, me, lg.playoff_teams)
        eff = d.PF / d.MaxPF
        print(f"\n== {name} {season}: record {act[me] + med[me]:.0f}-{(len(W) * (2 if lg.median else 1)) - act[me] - med[me]:.0f}, seed {seeds.index(me) + 1}/{lg.n}, "
              f"PF {d.PF[me]:.0f} (rank {int(d.PF.rank(ascending=False)[me])}), eff {eff[me]:.1%} (rank {int(eff.rank(ascending=False)[me])}, lg {eff.mean():.1%})")
        for c in comps:
            print(f"   {c:8s} {dev[c][me]:+7.1f} pts vs median team = {dev[c][me] * slope:+5.2f} wins   rank {rk[c][me]:2d}   (league sd {dev[c].std():.0f})")
        opp = reg.merge(reg, on=["week", "mid"], suffixes=("", "_o"))
        opp = opp[opp.rid != opp.rid_o].groupby("rid").pts_o.sum()
        print(f"   schedule luck: {act[me]:.0f} H2H wins vs {exp:.1f} expected (80% range {ci[0]:.0f}-{ci[1]:.0f}); a random schedule does this badly or worse {pct:.0%}; "
              f"playoffs in {po:.0%} of schedules; points against rank {int(opp.rank(ascending=False)[me])} most")
        T = title_odds(W, seeds[:6], me) if me in seeds[:6] else 0.0
        print(f"   title odds entering playoffs from actual seed: {T:.0%} (coin-flip share 17%)")
        out.append({"league": name, "PF_rank": d.PF.rank(ascending=False)[me], **{c: dev[c][me] for c in comps}, **{c + "_w": dev[c][me] * slope for c in comps},
                    "h2h": act[me], "exp_h2h": exp, "title_odds": T, "slope": slope})
        d.round(1).to_csv(RES / f"diagnosis_{name}_{season}.csv")
    pd.DataFrame(out).round(2).to_csv(RES / f"diagnosis_{season}.csv", index=False)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2026)
