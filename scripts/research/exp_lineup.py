"""Start/sit methods replayed on every real roster in my leagues (all teams). Offence slots only.

    python scripts/research/exp_lineup.py
Models were fitted on 2019-2022, so 2023-2026 is the holdout. Uncertainty is clustered by NFL week, because teams in the same
week share the same players.
"""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

import numpy as np
import pandas as pd

from data import CACHE, HALF, OFF, RES, players
from leagues import FLEX, ME, available, best_lineup, espn_league, espn_matchups, league, matchups, points_table, projections_table

METHODS = ["S", "E", "ecr_pts", "S+E", "S+E+vegas", "S+E+matchup", "S+E+usage (xFP)", "blend3", "ML"]


@lru_cache
def model_panel():
    d = pd.read_parquet(CACHE / "weekly_models.parquet")
    return {s: g.set_index(["week", "pid"]) for s, g in d.groupby("season")}


def vor_flex_lineup(vals, pos, starters, league_vals, lpos, n):
    """The app's rule: dedicated slots by value, then flex by value over replacement (league-wide pool of rostered players)."""
    from types import SimpleNamespace

    from ffdo.engine.replacement import replacement_levels
    lev = replacement_levels(league_vals, lpos, SimpleNamespace(starting_slots=tuple(starters), num_teams=n))
    left, ch = sorted(vals, key=lambda p: -vals[p]), []
    for s in [s for s in starters if s not in FLEX] + [s for s in starters if s in FLEX]:
        ok = FLEX.get(s, (s,))
        c = [p for p in left if pos[p] in ok]
        if c:
            b = max(c, key=lambda p: vals[p] - (lev[pos[p]] if s in FLEX else 0))
            ch.append(b)
            left.remove(b)
    return ch


def one(job):
    name, season = job
    pos = players().pos.to_dict()
    lg = espn_league() if name == "espn" else league(name, season)
    mu = espn_matchups() if name == "espn" else matchups(name, season)
    starters = [s for s in lg.starters if s in OFF or s in FLEX]
    A = points_table(lg.scoring, season)
    key = json.dumps(lg.scoring, sort_keys=True)
    ratio = projections_table(key, season) / projections_table(json.dumps(HALF, sort_keys=True), season).replace(0, np.nan)
    M = model_panel()[season]
    last = 15 if season == 2026 else 17
    rows = []
    for w, g in mu[mu.week <= last].groupby("week"):
        if w not in M.index.get_level_values(0):
            continue
        m = M.loc[w]
        rt = ratio[w].reindex(m.index).fillna(1.0).clip(.3, 3)
        P = {c: (m[c].fillna(m["S+E"]) * rt).where(m[c].fillna(m["S+E"]) > 0) for c in METHODS}
        prev = M[(M.index.get_level_values(0) < w) & (M.index.get_level_values(0) >= w - 3)]["S+E"].groupby(level=1).last()
        P = {c: v.dropna().to_dict() for c, v in P.items()}
        act = A[w].to_dict()
        allr = {p for r in g.players for p in r if p in P["S"] and pos.get(p) in OFF}
        lv, lp = {p: P["S"][p] for p in allr}, {p: pos[p] for p in allr}
        for r in g.itertuples():
            ros = [p for p in r.players if pos.get(p) in OFF]
            st = [p for p in r.starters if pos.get(p) in OFF]
            if len(st) < len(starters) - 2 or r.pts <= 0:
                continue  # abandoned or eliminated team
            o = {"league": name, "season": season, "week": w, "rid": r.rid, "me": r.rid == ME[name],
                 "manager": sum(act.get(p, 0.0) for p in st), "hindsight": best_lineup({p: act.get(p, 0.0) for p in ros}, pos, starters)[0]}
            for c in METHODS:
                _, ch = best_lineup({p: P[c][p] for p in ros if p in P[c]}, pos, starters)
                o[c] = sum(act.get(p, 0.0) for p in ch)
            ch = vor_flex_lineup({p: P["S"][p] for p in ros if p in P["S"]}, pos, starters, lv, lp, lg.n)
            o["app (S, flex by VOR)"] = sum(act.get(p, 0.0) for p in ch)
            # worst case: nobody tells me about players scratched after a normal week of projections
            v = {p: P["S+E"].get(p, 0.0) for p in ros}
            stale = {p: float(prev[p]) for p in ros if v[p] <= 0 and p in prev.index}
            o["_stale"] = len(stale)
            rows.append(o)
    return pd.DataFrame(rows)


def compare(x, base, cols):
    out = {}
    for c in cols:
        d = (x[c] - x[base])
        wk = d.groupby([x.season, x.week]).mean()
        out[c] = {"pts/week": x[c].mean(), "gain": wk.mean(), "se": wk.std() / np.sqrt(len(wk)), "gain 23-26": wk.loc[2023:].mean(), "se 23-26": wk.loc[2023:].std() / np.sqrt(len(wk.loc[2023:])),
                  "seasons up": f"{(d.groupby(x.season).mean() > 0).sum()}/{x.season.nunique()}", "sit/start changed": (d.abs() > .01).mean()}
    return pd.DataFrame(out).T


if __name__ == "__main__":
    jobs = [j for j in available() if j[1] >= 2021] + [("espn", 2026)]
    with ProcessPoolExecutor(6) as ex:
        x = pd.concat(ex.map(one, jobs), ignore_index=True)
    x.to_parquet(CACHE / "lineups.parquet")
    cols = ["manager", "S", *METHODS[1:], "hindsight"]
    print(f"{len(x)} team-weeks, {x.groupby(['league', 'season']).ngroups} league-seasons; gain vs the app's current rule")
    pd.set_option("display.width", 200)
    r = compare(x, "app (S, flex by VOR)", cols)
    print(r.to_string(float_format=lambda v: f"{v:.2f}"))
    r.to_csv(RES / "lineup_methods.csv")
    print("\nby league: flex bug cost (S minus app), Vegas blend gain over S, my own gain/loss vs S+E")
    for l, g in x.groupby("league"):
        me = g[g.me]
        print(f"  {l:9s} flex fix {(g.S - g['app (S, flex by VOR)']).mean():+.2f}/wk | vegas {(g['S+E+vegas'] - g.S).mean():+.2f} | typical manager vs S+E {(g.manager - g['S+E']).mean():+.2f} | me vs S+E {(me.manager - me['S+E']).mean():+.2f} (n={len(me)})")
