"""Does machine learning help if it (a) keeps learning every week and (b) sees far more nflverse data?

    python scripts/research/exp_ml.py weekly [seed]   start/sit models, scored on every real lineup 2023-2026
    python scripts/research/exp_ml.py preseason   season-long projections, 2021-2025

"Retrained weekly" means: before each week the model is refitted on every earlier week, this season included.
"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from data import CACHE, OFF, RAW, RES, fix_team, id_maps, players
from weekly import FEATS

N = RAW / "nflverse"
YEARS = range(2016, 2027)


def when(d):
    return d.season.astype(int) * 100 + d.week.astype(int)


def game_logs():
    """One row per player-game from nflverse: usage, efficiency, tracking (Next Gen Stats) and charting (PFR) numbers."""
    gs, pf = id_maps()["gsis"], id_maps()["pfr"]
    L = []
    for y in YEARS:
        s = pd.read_parquet(N / f"stats_player_week_{y}.parquet")
        s = s[(s.season_type == "REG") & s.position.isin([*OFF, "FB"])].copy()
        s["pid"], s["team"], s["opp"] = s.player_id.map(gs), s.team.map(fix_team), s.opponent_team.map(fix_team)
        t = s.groupby(["team", "week"])[["carries", "attempts"]].transform("sum")
        s["carry_share"], s["team_plays"] = s.carries / t.carries.clip(lower=1), t.carries + t.attempts
        L.append(s)
    d = pd.concat(L)
    d["pos"] = d.position.replace("FB", "RB")
    d["epa"] = d[["passing_epa", "rushing_epa", "receiving_epa"]].sum(axis=1)
    keep = ["season", "week", "pid", "pos", "team", "opp", "fantasy_points", "target_share", "air_yards_share", "wopr", "receiving_air_yards", "receiving_yards_after_catch",
            "receiving_epa", "rushing_epa", "passing_epa", "passing_cpoe", "carry_share", "team_plays", "receiving_first_downs", "rushing_first_downs", "epa"]
    d = d[d.pid.notna()][keep].drop_duplicates(["season", "week", "pid"])
    sn = pd.concat([pd.read_parquet(N / f"snap_counts_{y}.parquet") for y in YEARS])
    sn = sn[sn.game_type == "REG"].assign(pid=lambda x: x.pfr_player_id.map(pf))[["season", "week", "pid", "offense_pct"]]
    ngs = {"receiving": ["avg_cushion", "avg_separation", "percent_share_of_intended_air_yards", "avg_yac_above_expectation"],
           "rushing": ["efficiency", "percent_attempts_gte_eight_defenders", "rush_yards_over_expected_per_att"],
           "passing": ["avg_time_to_throw", "aggressiveness", "completion_percentage_above_expectation"]}
    more = [sn]
    for k, c in ngs.items():
        x = pd.read_parquet(N / f"ngs_{k}.parquet")
        x = x[(x.season_type == "REG") & (x.week > 0)]  # week 0 holds full-season totals: using it would leak
        more.append(x.assign(pid=x.player_gsis_id.map(gs))[["season", "week", "pid", *c]])
    for k, c in (("rec", ["receiving_drop_pct"]), ("rush", ["rushing_yards_before_contact_avg", "rushing_yards_after_contact_avg", "rushing_broken_tackles"])):
        x = pd.concat([pd.read_parquet(N / f"pfr_{k}_{y}.parquet") for y in range(2018, 2027)])
        more.append(x[x.game_type == "REG"].assign(pid=lambda q: q.pfr_player_id.map(pf))[["season", "week", "pid", *c]])
    for x in more:
        x = x[x.pid.notna()].astype({"season": int, "week": int}).drop_duplicates(["season", "week", "pid"])
        d = d.merge(x, how="left", on=["season", "week", "pid"])
    d["t"] = when(d)
    return d.sort_values(["t", "pid"]).reset_index(drop=True)


ID = ["season", "week", "pid", "pos", "team", "opp", "t"]


def trailing(d, by, cols, half):
    """Exponentially weighted average up to and INCLUDING each row; joined below strictly before the target week."""
    d = d.sort_values("t")
    e = d.groupby(by)[cols].ewm(halflife=half).mean()
    return e.reset_index(level=list(range(len(by))), drop=True).reindex(d.index)


def before(k, src, by):
    """Latest src row strictly earlier than each row of k."""
    out = pd.merge_asof(k.sort_values("t"), src.sort_values("t"), on="t", by=by, allow_exact_matches=False)
    return out.set_index("row").reindex(k.row)


def extras(k, logs):
    """k: season, week, pid, pos, team, oppo of the player-weeks to predict. Returns new features, all from earlier games."""
    k = k[["season", "week", "pid", "pos", "team", "oppo"]].reset_index(drop=True)
    k["t"], k["row"] = when(k), np.arange(len(k))
    cols = [c for c in logs if c not in ID]
    p = logs[["t", "pid"]].join(trailing(logs, ["pid"], cols, 4).add_prefix("n_"))
    out = before(k[["t", "pid", "row"]], p, "pid").drop(columns=["t", "pid"])
    df = logs.groupby(["t", "opp", "pos"])[["fantasy_points", "epa"]].sum().reset_index()
    df = df[["t", "opp", "pos"]].join(trailing(df, ["opp", "pos"], ["fantasy_points", "epa"], 6).add_prefix("allowed_")).rename(columns={"opp": "oppo"})
    out = out.join(before(k[["t", "oppo", "pos", "row"]], df, ["oppo", "pos"])[["allowed_fantasy_points", "allowed_epa"]])
    # share of targets and carries left behind by teammates who played in the last five weeks but have no projection now
    a = logs[["season", "week", "pid", "team"]].join(p[["n_target_share", "n_carry_share"]])
    have = set(zip(k.t, k.pid))
    rows = []
    for (y, w), g in k.groupby(["season", "week"]):
        z = a[(a.season == y) & (a.week < w) & (a.week >= w - 5)].drop_duplicates("pid", keep="last")
        z = z[np.array([(y * 100 + w, q) not in have for q in z.pid], dtype=bool)]
        v = z.groupby("team")[["n_target_share", "n_carry_share"]].sum()
        rows.append(pd.DataFrame({"row": g.row, "vacated_targets": g.team.map(v.n_target_share).fillna(0), "vacated_carries": g.team.map(v.n_carry_share).fillna(0)}))
    return out.join(pd.concat(rows).set_index("row")).reset_index(drop=True)


NOPROJ = "nflverse only, no projections, weekly"


def fit(X, y, w=None, jobs=1, seed=0):
    import lightgbm as lgb
    q = lgb.LGBMRegressor(n_estimators=150, learning_rate=.06, num_leaves=15, min_child_samples=150, subsample=.8, subsample_freq=1, colsample_bytree=.7, reg_lambda=20, random_state=seed, n_jobs=jobs, verbose=-1)
    return q.fit(X, y, sample_weight=w)


VARIANTS = {  # name: (extra features, refit every week, half-life of old data in seasons)
    "ML frozen after 2022": (False, "never", None),
    "ML retrained each preseason": (False, "season", None),
    "ML retrained weekly": (False, "week", None),
    "ML retrained weekly, favours recent": (False, "week", 1.0),
    "ML frozen + nflverse": (True, "never", None),
    "ML retrained weekly + nflverse": (True, "week", None),
    "ML weekly + nflverse, favours recent": (True, "week", 1.0),
    NOPROJ: (True, "week", None),
}


def season_job(job):
    y, seed = job
    d = pd.read_parquet(CACHE / "ml_panel.parquet")
    new = [c for c in d if c.startswith(("n_", "allowed_", "vacated_"))]
    d["t"] = when(d)
    ok = d.avg >= 3
    out = d.loc[d.season == y, ["season", "week", "pid"]].copy()
    for nm, (ex, how, half) in VARIANTS.items():
        F = FEATS + (new if ex else [])
        base = d.avg
        if nm == NOPROJ:  # no projection, expert rank or anything computed from them
            F, base = [f for f in F if f not in ("S", "E", "avg", "ecr_pts", "ecr_sd", "dvp", "ytd_err")], d.avg * 0
        for w in sorted(d.week[d.season == y].unique()):
            if how == "week" or w == 1:
                cut = {"never": 202300, "season": y * 100, "week": y * 100 + w}[how]
                tr = d[ok & (d.season >= 2019) & (d.t < cut)]
                age = (y + w / 17) - (tr.season + tr.week / 17)
                q = fit(tr[F], tr.act - base[tr.index], None if half is None else .5 ** (age / half), seed=seed)
            m = (d.season == y) & (d.week == w)
            out.loc[m[m].index, nm] = (base[m] + q.predict(d.loc[m, F])).clip(lower=.05)
    return out


def start_worker(names):
    import exp_lineup
    exp_lineup.METHODS = names
    exp_lineup.model_panel = lambda: PANEL
    global PANEL
    d = pd.read_parquet(CACHE / "ml_preds.parquet")
    PANEL = {s: g.set_index(["week", "pid"]) for s, g in d.groupby("season")}


def lineups(job):
    import exp_lineup
    return exp_lineup.one(job)


def run_weekly(seed=0):
    from exp_lineup import compare
    from leagues import available
    d = pd.read_parquet(CACHE / "weekly_models.parquet").reset_index(drop=True)
    x = extras(d, game_logs())
    d = pd.concat([d, x], axis=1)
    d.to_parquet(CACHE / "ml_panel.parquet")
    print(f"{x.shape[1]} new features; share filled in for startable players: {x[d.avg >= 6].notna().mean().mean():.0%}")
    with ProcessPoolExecutor(4) as ex:
        P = pd.concat(ex.map(season_job, [(y, seed) for y in range(2023, 2027)]))
    d = d[d.season >= 2023].merge(P, on=["season", "week", "pid"])
    d.to_parquet(CACHE / "ml_preds.parquet")
    names = ["S", "S+E", "blend3", *VARIANTS]
    te = d[(d.avg >= 6) & (d.gp > 0)]
    print(f"\nplayer level, 2023-26, n={len(te)}")
    print(pd.DataFrame({c: {"rank corr": te.groupby(["season", "week", "pos"]).apply(lambda g: g[c].corr(g.act, method="spearman") if len(g) > 8 else np.nan, include_groups=False).mean(),  # noqa: B023
                            "avg miss": (te[c] - te.act).abs().mean()} for c in names}).T.round(4).to_string())
    jobs = [j for j in available() if j[1] >= 2023] + [("espn", 2026)]
    with ProcessPoolExecutor(6, initializer=start_worker, initargs=(names,)) as ex:
        r = pd.concat(ex.map(lineups, jobs), ignore_index=True)
    r.to_parquet(CACHE / "ml_lineups.parquet")
    print(f"\nreal lineups 2023-26: {len(r)} team-weeks, points per week")
    rows = {}
    late = r.week >= 10
    for c in names[1:]:
        o = {}
        for b, tag in (("S", "vs Sleeper"), ("S+E", "vs two-source avg")):
            w = (r[c] - r[b]).groupby([r.season, r.week]).mean()
            o[tag], o["se " + tag[3:6]] = w.mean(), w.std() / np.sqrt(len(w))
        o |= {str(y): v for y, v in w.groupby(level=0).mean().items()}
        q = (r[c] - r["S+E"])[late].groupby([r.season, r.week]).mean()
        o["weeks 10+"] = q.mean()
        rows[c] = o
    print("(season and week 10+ columns are against the two-source average)")
    T = pd.DataFrame(rows).T.round(2)
    print(T.to_string())
    T.to_csv(RES / "ml_weekly.csv")
    print("\ndirect comparisons, points per week")
    for a, b in (("ML retrained weekly", "ML retrained each preseason"), ("ML retrained weekly", "ML frozen after 2022"), ("ML retrained weekly + nflverse", "ML retrained weekly"), ("ML retrained weekly", "blend3"), (NOPROJ, "S")):
        w = (r[a] - r[b]).groupby([r.season, r.week]).mean()
        q = w[w.index.get_level_values(1) >= 10]
        print(f"  {a} minus {b}: {w.mean():+.2f} (se {w.std() / np.sqrt(len(w)):.2f}); weeks 10+ {q.mean():+.2f} (se {q.std() / np.sqrt(len(q)):.2f})")
    red = r[r.league.isin(["pvegas", "boomers", "espn"])]
    print("redraft leagues only, vs two-source average:", {c: round(float((red[c] - red["S+E"]).groupby([red.season, red.week]).mean().mean()), 2) for c in VARIANTS})


def run_preseason():
    """Season points beyond the market and projections, from last year's nflverse numbers. Each test year trains on earlier years only."""
    from sklearn.linear_model import RidgeCV
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    from tables import build
    lg, pl = game_logs(), players()
    cols = [c for c in lg if c not in ID]
    parts = []
    for y in range(2018, 2026):
        t = build("boomers", y)
        d = t["df"].copy()
        d["y"], d["act"] = y, t["act"].sum(1)
        d = d[(d.adp < 200) | (d.proj > 60)]
        for back in (1, 2):
            h = lg[lg.season == y - back].groupby("pid")[cols].mean()
            h["games"] = lg[lg.season == y - back].groupby("pid").size()
            d = d.join(h.add_prefix(f"y{back}_"))
        h2 = lg[(lg.season == y - 1) & (lg.week >= 10)].groupby("pid")[["fantasy_points", "target_share", "carry_share", "offense_pct"]].mean()
        d = d.join(h2.add_prefix("late_"))
        d["age"] = y - pd.to_datetime(d.index.map(pl.birth), errors="coerce").year
        parts.append(d)
    d = pd.concat(parts)
    d["posn"] = d.pos.map({p: i for i, p in enumerate(OFF)})
    d["base"] = (.83 * d.proj + d.adp_pts) / 2
    F0 = ["proj", "adp_pts", "adp", "posn", "age"]
    F1 = F0 + [c for c in d if c.startswith(("y1_", "y2_", "late_"))]
    out = []
    for y in range(2021, 2026):
        tr, te = d[d.y < y], d[d.y == y].copy()
        for nm, F in (("ML, no nflverse", F0), ("ML + nflverse", F1)):
            import lightgbm as lgb
            q = lgb.LGBMRegressor(n_estimators=150, learning_rate=.03, num_leaves=7, min_child_samples=40, colsample_bytree=.5, subsample=.8, subsample_freq=1, reg_lambda=20, random_state=0, n_jobs=6, verbose=-1)
            te[nm] = te.base + q.fit(tr[F], tr.act - tr.base).predict(te[F])
        med = tr[F1].median()
        r = make_pipeline(StandardScaler(), RidgeCV(np.logspace(1, 5, 15)))
        te["linear + nflverse"] = te.base + r.fit(tr[F1].fillna(med), tr.act - tr.base).predict(te[F1].fillna(med))
        out.append(te)
    te = pd.concat(out)
    res = {}
    for c in ("proj", "adp_pts", "base", "ML, no nflverse", "ML + nflverse", "linear + nflverse"):
        rho = te.groupby(["y", "pos"]).apply(lambda g: g[c].corr(g.act, method="spearman"), include_groups=False).groupby("y").mean()  # noqa: B023
        v = te[c] * (.83 if c == "proj" else 1)
        res[c] = {"rank corr": rho.mean(), "avg miss": (v - te.act).abs().mean(), **rho.to_dict()}
    print(f"\nseason points, 2021-25, n={len(te)}, {len(F1)} features (base = average of projection and ADP)")
    print(pd.DataFrame(res).T.round(3).to_string())
    pd.DataFrame(res).T.to_csv(RES / "ml_preseason.csv")


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    {"weekly": run_weekly, "preseason": run_preseason}[sys.argv[1]](*map(int, sys.argv[2:]))
