"""Player-week panel for start/sit research, and the models tested on it.

Each row is a player projected by Sleeper or ESPN in a week. Features use only earlier weeks, that week's projections,
the Friday FantasyPros scrape, and closing betting lines (public before kickoff). Target: half-PPR points.
    python scripts/research/weekly.py        builds the panel, fits on 2019-2022, tests on 2023-2026
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data import CACHE, HALF, OFF, RAW, ecr, espn_proj, fix_team, id_maps, players, score, weekly_proj, weekly_stats

F = CACHE / "weekly_panel.parquet"


def games():
    g = pd.read_csv(RAW / "nflverse/games.csv")
    g = g[(g.game_type == "REG") & g.season.between(2018, 2026)]
    rows = []
    for me, op, sg in (("home_team", "away_team", 1), ("away_team", "home_team", -1)):
        rows.append(pd.DataFrame({"season": g.season, "week": g.week, "team": g[me].map(fix_team), "oppo": g[op].map(fix_team), "home": sg == 1,
                                  "itt": g.total_line / 2 + sg * g.spread_line / 2, "spread": sg * g.spread_line, "total": g.total_line,
                                  "wind": g.wind.where(g.roof.isin(["outdoors", "open"]), 0), "temp": g.temp, "gameday": g.gameday, "gametime": g.gametime, "played": g.result.notna()}))
    return pd.concat(rows)


def panel(refresh=False):
    if F.exists() and not refresh:
        return pd.read_parquet(F)
    pos = players().pos
    a = weekly_proj()
    a = a[a.week <= 17]
    A = pd.DataFrame({"season": a.season, "week": a.week, "pid": a.pid, "team": a.team.map(fix_team), "S": score(a, HALF)})
    e = espn_proj()
    e = e[(e.week.between(1, 17)) & (e.source == "proj") & e.pid.notna()]
    E = pd.DataFrame({"season": e.season, "week": e.week, "pid": e.pid, "E": score(e, HALF)}).groupby(["season", "week", "pid"]).E.max().reset_index()
    d = A.drop_duplicates(["season", "week", "pid"]).merge(E, how="outer", on=["season", "week", "pid"])
    d["pos"] = d.pid.map(pos)
    d = d[d.pos.isin(OFF)]
    g = games()
    wk = weekly_stats()
    wk = wk[(wk.week <= 17)]
    st = pd.DataFrame({"season": wk.season, "week": wk.week, "pid": wk.pid, "act": score(wk, HALF), "gp": wk.gp.fillna(0), "steam": wk.team.map(fix_team),
                       "snap": (wk.off_snp / wk.tm_off_snp) if "off_snp" in wk else np.nan, "tgt": wk.rec_tgt.fillna(0) if "rec_tgt" in wk else 0, "car": wk.rush_att.fillna(0)})
    d = d.merge(st, how="left", on=["season", "week", "pid"])
    d["team"] = d.team.fillna(d.steam)
    d = d.merge(g, how="left", on=["season", "week", "team"])
    d = d[d.played.fillna(False).astype(bool)]
    d["act"], d["gp"] = d.act.fillna(0.0), d.gp.fillna(0.0)
    d[["S", "E"]] = d[["S", "E"]].fillna(0.0)
    d = d[(d.S > 0) | (d.E > 0)]
    # expected points (ffopportunity), lagged below
    m, xs = id_maps()["gsis"], []
    for y in range(2018, 2027):
        x = pd.read_parquet(RAW / f"nflverse/ep_weekly_{y}.parquet", columns=["season", "week", "player_id", "total_fantasy_points_exp"])
        xs.append(x)
    x = pd.concat(xs)
    x["pid"], x["season"], x["week"] = x.player_id.map(m), x.season.astype(int), x.week.astype(int)
    d = d.merge(x[["season", "week", "pid", "total_fantasy_points_exp"]].dropna().drop_duplicates(["season", "week", "pid"]).rename(columns={"total_fantasy_points_exp": "xfp"}), how="left", on=["season", "week", "pid"])
    d = d.sort_values(["pid", "season", "week"])
    pl = d.gp > 0
    for c in ("act", "xfp", "snap", "tgt", "car"):
        z = d[c].where(pl)
        grp = z.groupby([d.pid, d.season])
        d["l3_" + c] = grp.transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
        d["ytd_" + c] = grp.transform(lambda s: s.shift(1).expanding().mean())
    base = ((d.S.where(d.S > 0) + d.E.where(d.E > 0)) / 2).fillna(d.S.where(d.S > 0)).fillna(d.E)
    d["avg"] = base
    err = (d.act - d.avg).where(pl)
    d["ytd_err"] = err.groupby([d.pid, d.season]).transform(lambda s: s.shift(1).expanding().mean())
    # points the opponent has allowed to the position relative to projection, earlier weeks only
    k = d[pl & (d.avg > 4)].assign(err=err).groupby(["season", "oppo", "pos", "week"]).err.sum().reset_index().sort_values("week")
    k["dvp"] = k.groupby(["season", "oppo", "pos"]).err.transform(lambda s: s.shift(1).expanding().mean())
    d = d.merge(k[["season", "oppo", "pos", "week", "dvp"]], how="left", on=["season", "oppo", "pos", "week"])
    # Friday expert ranks: last weekly scrape in the seven days before that week's Sunday
    r = ecr()
    r = r[(r.ecr_type == "wp") & r.page_type.str.startswith("weekly") & r.pid.notna()]
    sun = g[pd.to_datetime(g.gameday).dt.dayofweek == 6].groupby(["season", "week"]).gameday.min()
    parts = []
    dates = np.sort(r.scrape_date.unique())
    for (y, w), day in sun.items():
        day = pd.Timestamp(day)
        ok = dates[(dates < day) & (dates > day - pd.Timedelta(days=6))]
        if len(ok):
            q = r[r.scrape_date == ok[-1]]
            parts.append(pd.DataFrame({"season": y, "week": w, "pid": q.pid, "ecr_rk": q.ecr, "ecr_sd": q.sd, "ecr_best": q.best}).drop_duplicates("pid"))
    d = d.merge(pd.concat(parts), how="left", on=["season", "week", "pid"])
    # Injury report, known by Friday
    inj = []
    for y in range(2018, 2027):
        i = pd.read_parquet(RAW / f"nflverse/injuries_{y}.parquet")
        inj.append(pd.DataFrame({"season": i.season.astype(int), "week": i.week.astype(int), "pid": i.gsis_id.map(m), "status": i.report_status, "practice": i.practice_status}))
    inj = pd.concat(inj).dropna(subset="pid").drop_duplicates(["season", "week", "pid"], keep="last")
    d = d.merge(inj, how="left", on=["season", "week", "pid"])
    d.reset_index(drop=True).to_parquet(F)
    return d


FEATS = ["S", "E", "avg", "ecr_pts", "ecr_sd", "itt", "spread", "total", "wind", "home", "dvp", "l3_act", "ytd_act", "l3_xfp", "ytd_xfp", "l3_snap", "l3_tgt", "l3_car", "ytd_err", "week", "q", "posn"]


def add_ecr_points(d, train_max):
    """Expert positional rank -> points, with a curve fitted on seasons up to train_max only."""
    d["ecr_pts"] = np.nan
    for p in OFF:
        t = d[(d.pos == p) & (d.season <= train_max) & d.ecr_rk.notna() & (d.avg > 0)]
        c = np.polyfit(np.log(t.ecr_rk + 2), t.act, 2)
        m = (d.pos == p) & d.ecr_rk.notna()
        d.loc[m, "ecr_pts"] = np.polyval(c, np.log(d.ecr_rk[m] + 2))
    return d


def models(d, train=(2019, 2022)):
    """Adds prediction columns fitted only on the training seasons."""
    import lightgbm as lgb
    d = add_ecr_points(d.copy(), train[1])
    d["q"] = (d.status == "Questionable").astype(float)
    d["posn"] = d.pos.map({p: i for i, p in enumerate(OFF)})
    d["home"] = d.home.astype(float)
    tr = d[d.season.between(*train) & (d.avg >= 3)]
    d["S+E"] = d.avg
    # linear blend per position
    d["blend3"] = np.nan
    for p in OFF:
        t = tr[(tr.pos == p) & tr.ecr_pts.notna()]
        X = np.c_[t.S, t.E, t.ecr_pts, np.ones(len(t))]
        b = np.linalg.solve(X.T @ X + np.diag([5, 5, 5, 0]), X.T @ t.act)
        m = d.pos == p
        d.loc[m, "blend3"] = np.c_[d.S[m], d.E[m], d.ecr_pts[m].fillna(d.avg[m]), np.ones(m.sum())] @ b
    zero = (d.S <= 0) | (d.E <= 0)
    d.loc[zero, "blend3"] = d.avg[zero] * .9
    # simple single-factor adjustments to the average, coefficients from training seasons
    for nm, col in (("+vegas", "itt"), ("+matchup", "dvp"), ("+wind", "wind"), ("+recent form", "l3_act"), ("+usage (xFP)", "l3_xfp"), ("+past error", "ytd_err")):
        d["S+E" + nm] = d.avg
        for p in OFF:
            t = tr[(tr.pos == p) & tr[col].notna()]
            mu = t[col].mean() if col not in ("l3_act", "l3_xfp") else None
            z = (t[col] - mu) if mu is not None else (t[col] - t.avg)
            b = np.polyfit(z, t.act - t.avg, 1)[0]
            m = d.pos == p
            zz = (d[col][m] - mu) if mu is not None else (d[col][m] - d.avg[m])
            d.loc[m, "S+E" + nm] = d.avg[m] + b * zz.fillna(0)
    q = lgb.LGBMRegressor(n_estimators=300, learning_rate=.03, num_leaves=15, min_child_samples=150, subsample=.8, subsample_freq=1, colsample_bytree=.7, reg_lambda=20, random_state=0, n_jobs=6, verbose=-1)
    q.fit(tr[FEATS], tr.act - tr.avg)
    d["ML"] = d.avg + q.predict(d[FEATS])
    for c in d.columns:
        if c.startswith(("S+E", "blend3", "ML")):
            d[c] = d[c].clip(lower=.05)
    return d, q


COLS = ["S", "E", "ecr_pts", "S+E", "S+E+vegas", "S+E+matchup", "S+E+wind", "S+E+recent form", "S+E+usage (xFP)", "S+E+past error", "blend3", "ML"]

if __name__ == "__main__":
    d = panel(refresh=True)
    print("rows by season", d.groupby("season").size().to_dict(), "| with Friday ranks", d.ecr_rk.notna().groupby(d.season).mean().round(2).to_dict())
    d, q = models(d)
    d.to_parquet(CACHE / "weekly_models.parquet")
    te = d[(d.season >= 2023) & (d.avg >= 6) & (d.gp > 0) & d.ecr_pts.notna()]
    out = {}
    for c in COLS:
        r = te.groupby(["season", "week", "pos"]).apply(lambda g: g[c].rank().corr(g.act.rank()) if len(g) > 8 else np.nan, include_groups=False)
        out[c] = {"rank corr": r.mean(), "MAE": (te[c] - te.act).abs().mean(), **{f"rho {y}": v for y, v in r.groupby("season").mean().items()}}
    print(f"holdout 2023-26, startable players who played, n={len(te)}")
    print(pd.DataFrame(out).T.round(4).to_string())
    print("ML importances", dict(sorted(zip(FEATS, q.feature_importances_.tolist()), key=lambda z: -z[1])[:10]))
