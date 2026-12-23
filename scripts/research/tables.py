"""Per-season input tables for the simulator. Everything the *decision* side sees is dated before the draft."""
from __future__ import annotations

import pickle
from dataclasses import dataclass

import numpy as np
import pandas as pd

from data import CACHE, HALF, OFF, PPR, RAW, SEASON_START, asof_ecr, espn_proj, ffc, id_maps, jload, players, score, season_sleeper, weekly_stats

DRAFT_DATE = {**{y: f"{y}-09-05" for y in range(2010, 2018)}, **SEASON_START}  # every source is cut off strictly before kickoff
W = 17
NFLV = {"passing_yards": "pass_yd", "passing_tds": "pass_td", "passing_interceptions": "pass_int", "passing_2pt_conversions": "pass_2pt",
        "rushing_yards": "rush_yd", "rushing_tds": "rush_td", "rushing_2pt_conversions": "rush_2pt", "receptions": "rec", "receiving_yards": "rec_yd",
        "receiving_tds": "rec_td", "receiving_2pt_conversions": "rec_2pt", "rushing_first_downs": "rush_fd", "receiving_first_downs": "rec_fd"}

BOOMERS = {"pass_yd": .04, "pass_td": 6, "pass_int": -2, "pass_2pt": 2, "rush_yd": .1, "rush_td": 6, "rush_2pt": 2, "rec": .5, "rec_yd": .1, "rec_td": 6,
           "rec_2pt": 2, "fum_lost": -2, "fum": -1, "st_td": 6}
PVEGAS = {"pass_yd": .04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2, "rush_yd": .1, "rush_td": 6, "rush_2pt": 2, "rec": .5, "rec_yd": .1, "rec_td": 6,
          "rec_2pt": 2, "fum": -1, "st_td": 6}
ESPN = {**PPR, "pass_int": -2, "st_td": 0}
CHOPPED = {**HALF, "pass_td": 6, "pass_int": -4, "rush_fd": .5, "rec_fd": .5}
SCORING = {"boomers": BOOMERS, "pvegas": PVEGAS, "espn": ESPN, "chopped": CHOPPED}


@dataclass(frozen=True)
class Cfg:
    """League shape with K and DEF removed (streamed by everyone, no measurable draft edge)."""
    key: str
    teams: int
    ded: tuple  # QB RB WR TE
    flex: int
    sf: int
    bench: int
    po_start: int
    median: bool
    ppr: bool

    @property
    def rounds(self):
        return sum(self.ded) + self.flex + self.sf + self.bench


CFG = {"boomers": Cfg("boomers", 12, (1, 2, 2, 1), 1, 0, 5, 15, True, False), "pvegas": Cfg("pvegas", 12, (1, 2, 3, 1), 1, 0, 5, 14, True, False),
       "espn": Cfg("espn", 10, (1, 2, 2, 1), 1, 0, 6, 15, False, True), "chopped": Cfg("chopped", 13, (1, 2, 2, 1), 2, 0, 6, 15, False, False)}


def nflv_points(season, scoring):
    d = pd.read_parquet(RAW / f"nflverse/stats_player_week_{season}.parquet")
    d = d[(d.season_type == "REG") & (d.week <= W)].rename(columns=NFLV)
    d["fum_lost"] = d.get("rushing_fumbles_lost", 0) + d.get("receiving_fumbles_lost", 0) + d.get("sack_fumbles_lost", 0)
    d["fum"] = d.get("rushing_fumbles", 0) + d.get("receiving_fumbles", 0) + d.get("sack_fumbles", 0)
    d["pts"] = score(d, scoring)
    return d


_curve_cache: dict = {}


def curve_points(lg_key, season):
    """(pos -> (a, b)) with E[points] = a - b*log(rank+1.5), fitted ONLY on seasons before `season` (2010 onward).
    Rank is positional ADP rank; points are weeks 1-17 totals including zeros for injured players."""
    key = (lg_key, season)
    if key in _curve_cache:
        return _curve_cache[key]
    f = CACHE / f"rank_points_{lg_key}.pkl"
    if f.exists():
        tab = pickle.loads(f.read_bytes())
    else:
        from data import norm
        tab = {}
        for y in range(2010, 2026):
            n = nflv_points(y, SCORING[lg_key])
            tot = n.groupby("player_id").pts.sum()
            nm = n.drop_duplicates("player_id")
            byname = {(norm(a), {"FB": "RB", "HB": "RB"}.get(p, p)): i for a, p, i in zip(nm.player_display_name, nm.position, nm.player_id)}
            d, _ = ffc("half-ppr" if y >= 2018 else "ppr", 12, y)
            d = d[d.pos.isin(OFF)].sort_values("adp")
            d["rk"] = d.groupby("pos").cumcount() + 1
            d["pts"] = [tot.get(byname.get((norm(a), p)), 0.0) for a, p in zip(d.name, d.pos)]
            tab[y] = d[["pos", "rk", "pts", "name"]]
        f.write_bytes(pickle.dumps(tab))
    d = pd.concat([tab[y] for y in tab if y < season])
    out = {}
    for p in OFF:
        x = d[d.pos == p]
        b, a = np.polyfit(np.log(x.rk + 1.5), x.pts, 1)
        out[p] = (a, -b)
    _curve_cache[key] = out
    return out


def rank_to_points(order: pd.Series, pos: pd.Series, lg_key, season) -> pd.Series:
    """order: lower = better. Returns history-implied season points for each player's positional rank."""
    c = curve_points(lg_key, season)
    rk = order.groupby(pos).rank(method="first")
    return pd.Series([max(0.0, c[p][0] - c[p][1] * np.log(r + 1.5)) for p, r in zip(pos, rk)], index=order.index)


def build(lg_key: str, season: int, refresh=False) -> dict:
    f = CACHE / f"table_{lg_key}_{season}.pkl"
    if f.exists() and not refresh:
        return pickle.loads(f.read_bytes())
    sc, cfg, pl = SCORING[lg_key], CFG[lg_key], players()
    ws = weekly_stats()
    ws = ws[ws.season == season]
    act = pd.DataFrame({"pid": ws.pid, "week": ws.week, "v": score(ws, sc)}).pivot_table(index="pid", columns="week", values="v", aggfunc="sum")
    from leagues import projections_table
    import json
    P = projections_table(json.dumps(sc, sort_keys=True), season)

    fmt = "ppr" if cfg.ppr else "half-ppr"
    fa, meta = ffc(fmt, 12, season)
    fa = fa[fa.pid.notna()].drop_duplicates("pid").set_index("pid")
    ss = season_sleeper(season)
    col = "adp_ppr" if cfg.ppr else "adp_half_ppr"
    sl = ss[col][ss[col] < 900] if col in ss else pd.Series(dtype=float)
    sl_half = ss["adp_half_ppr"][ss["adp_half_ppr"] < 900] if "adp_half_ppr" in ss else pd.Series(dtype=float)
    if len(sl) < 100:
        sl = fa.adp
        sl_half = ffc("half-ppr", 12, season)[0].dropna(subset="pid").drop_duplicates("pid").set_index("pid").adp

    e = espn_proj()
    e = e[(e.season == season) & (e.week == 0) & (e.source == "proj") & e.pid.notna()]
    ep = pd.Series(score(e, sc).to_numpy(), index=e.pid.to_numpy())
    ep = ep.groupby(level=0).max()
    if season in (2023, 2026):
        ep = ep * np.nan
    try:
        er = asof_ecr("ro", DRAFT_DATE[season]).ecr
    except LookupError:
        er = pd.Series(dtype=float)
    try:
        bo = asof_ecr("bo", DRAFT_DATE[season])
        bo_r = bo.ecr
    except LookupError:
        bo_r = pd.Series(dtype=float)

    rel = P[(P.reindex(columns=range(1, 18)) >= 4).sum(axis=1) >= 1].index
    ids = [p for p in sorted(set(sl[sl < 260].index) | set(fa.index) | set(ep[ep > 40].index) | set(er[er < 260].index) | set(rel))
           if pl.pos.get(p) in OFF]
    pos = pl.pos.reindex(ids)
    big = 400.0
    adp = sl.reindex(ids).fillna(fa.adp.reindex(ids)).fillna(big)
    df = pd.DataFrame({"name": pl.name.reindex(ids), "pos": pos, "adp": adp, "adp_half": sl_half.reindex(ids).fillna(big),
                       "ffc": fa.adp.reindex(ids), "ffc_sd": fa.sd.reindex(ids), "espn": ep.reindex(ids), "ecr": er.reindex(ids), "bo": bo_r.reindex(ids)})
    # projections that are clean for the season
    if season == 2026:
        import gzip
        import json as js
        from data import ROOT
        rows = js.loads(gzip.open(ROOT / "data/snapshots/2026-08-22-draft-day/projections_2026.json.gz").read())
        s26 = pd.DataFrame.from_dict({r["player_id"]: r.get("stats") or {} for r in rows}, orient="index")
        df["proj"] = score(s26, sc).reindex(ids)
        a26 = s26[col].reindex(ids)
        df["adp"] = a26.where(a26 < 900).fillna(df.adp)
        h26 = s26["adp_half_ppr"].reindex(ids)
        df["adp_half"] = h26.where(h26 < 900).fillna(big)
    else:
        df["proj"] = df.espn
    df["adp_pts"] = rank_to_points(df.adp + np.arange(len(df)) * 1e-6, df.pos, lg_key, season).where(df.adp < big, 0.0)
    if len(er):
        df["ecr_pts"] = rank_to_points(df.ecr.fillna(big) + np.arange(len(df)) * 1e-6, df.pos, lg_key, season).where(df.ecr.notna(), 0.0)
    else:
        df["ecr_pts"] = np.nan
    if season == 2023:  # ESPN's season file is damaged at source: scale week-1 projections by typical games
        wk1 = P[1].reindex(ids).fillna(0.0) * 15.0
        df["proj"] = wk1.where(wk1 > 0, df.ecr_pts)
    df["proj"] = df.proj.fillna(0.0)
    order = df.adp.sort_values(kind="stable").index  # ties stay in id order, so every run builds the same board
    df = df.loc[order]
    A = act.reindex(index=order, columns=range(1, W + 1)).fillna(0.0)
    WP = P.reindex(index=order, columns=range(1, W + 1)).fillna(0.0)
    tab = {"df": df, "act": A.to_numpy(np.float64), "wp": WP.to_numpy(np.float64), "pos": np.array([OFF.index(p) for p in df.pos], np.int64), "meta": meta, "season": season}
    f.write_bytes(pickle.dumps(tab))
    return tab


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    import sys
    keys = sys.argv[1:] or list(CFG)
    for k in keys:
        curve_points(k, 2026)
    jobs = [(k, y, True) for k in keys for y in range(2018, 2027)]
    with ProcessPoolExecutor(6) as ex:
        for (k, y, _), t in zip(jobs, ex.map(build, *zip(*jobs))):
            print(k, y, len(t["df"]), "adp<250:", int((t["df"].adp < 250).sum()), "proj>50:", int((t["df"].proj > 50).sum()), "ecr:", int(t["df"].ecr.notna().sum()))
