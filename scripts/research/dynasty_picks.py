"""Rookie picks: what they become, what managers pay for them, and whether the app's pick values hold up.   python scripts/research/dynasty_picks.py"""
import numpy as np
import pandas as pd

import crawl
import gzip
import json
from data import CACHE, SEASON_START
from dynasty import YEARS, asof, births, panel, production


def drafts():
    """Every pick of every completed rookie draft: league-season, overall pick, player."""
    rows = []
    for o in ALL:
        y = o["league"]["season"]
        for d in o["drafts"]:
            p = d.get("picks") or []
            if d["type"] in ("linear", "snake") and 2 <= max([x[1] for x in p], default=0) <= 6:
                rows += [(o["league"]["league_id"], y, x[1], (x[1] - 1) * 12 + x[2], x[0], str(x[4])) for x in p if not x[6]]
    return pd.DataFrame(rows, columns=["league", "season", "round", "slot", "pick", "pid"])


def trades():
    """Two-team offseason trades as two sides: players (by id) and picks (season, round)."""
    rows = []
    for o in ALL:
        y = o["league"]["season"]
        for t in o["trades"]:
            if len(t["rids"]) != 2 or t["faab"]:
                continue
            a, b = t["rids"]
            when = pd.Timestamp(t["ts"], unit="ms")
            s = {r: ([str(p) for p, q in t["adds"].items() if q == r], [(k[0], k[1]) for k in t["picks"] if k[4] == r]) for r in (a, b)}
            rows.append((o["league"]["league_id"], y, when, s[a][0], s[a][1], s[b][0], s[b][1]))
    return pd.DataFrame(rows, columns=["league", "season", "when", "pa", "ka", "pb", "kb"])


def mono(x, v, w):
    """Smooth falling curve: value = a * exp(-b * pick), least squares on a grid."""
    best = min(((np.average((v - (a := np.average(v * np.exp(-b * x), weights=w) / np.average(np.exp(-2 * b * x), weights=w)) * np.exp(-b * x)) ** 2, weights=w), a, b) for b in np.linspace(.005, .2, 60)))
    return best[1], best[2]


if __name__ == "__main__":
    pd.set_option("display.width", 230)
    ALL = [json.loads(gzip.decompress(f.read_bytes())) for f in sorted(crawl.DYN.glob("*.json.gz"))]
    P = panel()
    D = drafts()
    V = {y: production(y)["var"] for y in range(2020, 2027)}
    for h in range(3):
        D[f"y{h}"] = [V[s + h].get(p, 0.0) if s + h in V else np.nan for s, p in zip(D.season, D.pid)]
    rk = P.pivot_table(index="pid", columns="season", values="market")
    get = lambda p, y: rk[y].get(p, np.nan) if y in rk else np.nan  # noqa: E731
    D["rank0"] = [get(p, s) for p, s in zip(D.pid, D.season)]
    D["rank1"] = [get(p, s + 1) for p, s in zip(D.pid, D.season)]
    D = D[(D.season >= 2020) & (D.season <= 2026)]
    print(f"{D.groupby(['league', 'season']).ngroups} rookie drafts, {len(D)} picks; {D.groupby('season').league.nunique().to_dict()}")
    D["bucket"] = pd.cut(D.pick, [0, 1, 3, 6, 9, 12, 18, 24, 36, 48], labels=["1.01", "1.02-3", "1.04-6", "1.07-9", "1.10-12", "2.01-6", "2.07-12", "3rd", "4th"])
    # one season's class is one observation: average inside a class first
    c = D.groupby(["season", "bucket"], observed=True).agg(y0=("y0", "mean"), y1=("y1", "mean"), y2=("y2", "mean"), hit=("y1", lambda s: (s > 40).mean() if s.notna().any() else np.nan), rank0=("rank0", "median"), rank1=("rank1", "median"))
    t = c.groupby("bucket", observed=True).agg(["mean"]).droplevel(1, axis=1)
    t["se of y1"] = c.y1.groupby("bucket", observed=True).agg(lambda s: s.std() / np.sqrt(s.count()))
    print("value above replacement by season after the draft; hit = 40+ in year 2; rank = superflex dynasty rank that September and a year later")
    print(t.round(2).to_string())

    from ffdo.domain.constants import PICK_VALUE_CURVE
    app = lambda n: PICK_VALUE_CURVE.get((n - 1) // 12 + 1, {}).get("exact", {}).get((n - 1) % 12 + 1, PICK_VALUE_CURVE.get((n - 1) // 12 + 1, {}).get("round_avg", -60))  # noqa: E731
    print("\ncan it order picks? rank correlation between a pick's assigned value and the class's real three-year (or as many as known) value, within one draft class")
    D["tot"] = D[["y0", "y1", "y2"]].mean(axis=1)
    rows = []
    for y in range(2021, 2026):
        tr, te = D[(D.season <= y - 1) & (D["y0"].notna())], D[(D.season == y) & (D.pick <= 48)]
        g = te.groupby("pick").tot.mean()
        a, b = mono(tr.pick.to_numpy(float), tr.y0.to_numpy(), np.ones(len(tr)))
        rows.append({"class": y, "app": g.corr(pd.Series({k: app(k) for k in g.index}), method="spearman"), "just the pick number": g.corr(pd.Series({k: -k for k in g.index}), method="spearman"),
                     "app, first round": g[g.index <= 12].corr(pd.Series({k: app(k) for k in range(1, 13)}), method="spearman"),
                     "pick number, first round": g[g.index <= 12].corr(pd.Series({k: -k for k in range(1, 13)}), method="spearman")})
    r = pd.DataFrame(rows).set_index("class")
    print(r.round(2).to_string()), print("mean", r.mean().round(2).to_dict())

    T = trades()
    T = T[T.season.between(2021, 2026)]
    print(f"\n{len(T)} two-team offseason trades in {T.league.nunique()} league-seasons; {((T.ka.str.len() + T.kb.str.len()) > 0).mean():.0%} include picks")
    # one player straight for one pick
    one = []
    for r in T.itertuples():
        for p, k, p2, k2 in ((r.pa, r.ka, r.pb, r.kb), (r.pb, r.kb, r.pa, r.ka)):
            if len(p) == 1 and not k and not p2 and len(k2) == 1:
                try:
                    m = asof("dsf", r.when, 35)["rank"].get(p[0], np.nan)
                except LookupError:
                    m = np.nan
                b = births().get(p[0])
                one.append((r.league, r.season, r.when, p[0], k2[0][0] - r.season, k2[0][1], m, (r.when - b).days / 365.25 if pd.notna(b) else np.nan))
    O = pd.DataFrame(one, columns=["league", "season", "when", "pid", "ahead", "round", "rank", "age"])
    O["before"] = O["when"] < pd.to_datetime(O.season.map(lambda y: f"{y}-04-24"))
    for h in range(3):
        O[f"y{h}"] = [V[s + h].get(p, 0.0) if s + h in V else np.nan for s, p in zip(O.season, O.pid)]
        cls = D.groupby(["season", "round"])[f"y{h}"].mean()
        O[f"k{h}"] = [cls.get((s + a, q), np.nan) if a == 0 else (cls0.get((s + a, q), np.nan) if (cls0 := D.groupby(["season", "round"])[f"y{h - a}"].mean() if h >= a else {}) is not None and h >= a else 0.0) for s, a, q in zip(O.season, O.ahead, O["round"])]
    O["rank_next"] = [get(p, s + 1) if s < 2026 else np.nan for p, s in zip(O.pid, O.season)]
    O.to_parquet(CACHE / "dynasty_pick_trades.parquet")
    print("one player straight for one pick: what the pick bought")
    g = O[O.ahead.between(0, 2) & (O["round"] <= 4)].groupby(["round", "ahead"])
    print(g.agg(n=("pid", "size"), rank=("rank", "median"), age=("age", "median"), player_y0=("y0", "mean"), pick_y0=("k0", "mean"), player_y1=("y1", "mean"), pick_y1=("k1", "mean"), player_y2=("y2", "mean"), pick_y2=("k2", "mean")).round(1).to_string())
    print("player minus pick, by season (value above replacement)")
    for q in (1, 2, 3):
        for h in range(3):
            x = O[(O["round"] == q) & (O.ahead <= 1)]
            e = (x[f"y{h}"] - x[f"k{h}"]).groupby(x.season).mean().dropna()
            print(f"  round {q}, season {h + 1}: {e.mean():+.1f} ±{e.std() / np.sqrt(len(e)):.1f} ({(e > 0).sum()}/{len(e)})", e.round(0).to_dict())

    # what a pick is worth on the app's own player scale: match its three-year production to players the market ranks
    from dynasty import app_values
    a, b = mono(*[np.array(z, float) for z in zip(*D[D.season.between(2021, 2024) & (D.pick <= 48)].groupby(["season", "pick"]).tot.mean().groupby("pick").mean().items())], np.ones(48))
    Q = P[P.season <= 2024].assign(tot=lambda x: x[["y0", "y1", "y2"]].mean(axis=1))
    Q = Q.merge(pd.concat([app_values(y).rename("v").to_frame().assign(season=y) for y in range(2021, 2025)]).rename_axis("pid").reset_index(), on=["pid", "season"], how="left")
    c = Q.groupby(np.round(np.log(Q.market + 5) * 6)).agg(rank=("market", "mean"), tot=("tot", "mean"), v=("v", "median"))
    print("\npick: average season value over three years, player with the same production, that player's value in the app, the app's own number for the pick")
    for n in (1, 2, 3, 4, 6, 8, 10, 12, 15, 18, 21, 24, 30, 36):
        r = np.interp(-a * np.exp(-b * n), -c.tot.cummin(), c["rank"])
        print(f"  {(n - 1) // 12 + 1}.{(n - 1) % 12 + 1:02d}  {a * np.exp(-b * n):5.1f}  rank {r:4.0f}  {np.interp(r, c['rank'], c.v.cummin()):6.1f}   app {app(n):6.1f}")
