"""Dynasty values: what each player cost before a season, and what he produced that season and the next two.

    python scripts/research/dynasty.py        which measure of value sees the future best, and what the market misprices

Superflex, 12 teams, one point per catch, like GDK (Room Temp IQ gives half). Prices are the last dated expert superflex dynasty ranking
before kickoff, first available for 2021. A season's value is points above a replacement starter while playing, never below zero, so an
injured or unplayed player counts as zero rather than being dropped.
"""
from functools import lru_cache
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tables
from data import CACHE, OFF, PPR, RAW, crosswalk, id_maps, norm, players, score, weekly_stats
from tables import CFG, DRAFT_DATE, SCORING, Cfg

SCORING["dynasty"] = {**PPR, "st_td": 6}
CFG["dynasty"] = Cfg("dynasty", 12, (1, 2, 3, 1), 2, 1, 15, 15, False, True)
SCORING["dynasty_half"] = {**PPR, "rec": .5, "st_td": 6}
CFG["dynasty_half"] = Cfg("dynasty_half", 12, (1, 2, 3, 1), 2, 1, 15, 15, False, False)
YEARS = range(2021, 2027)
REPL = {"QB": 26, "RB": 38, "WR": 54, "TE": 16}  # last startable player at each position in this format
HORIZON = (0, 1, 2)
MAX_AGE_DAYS = 14


@lru_cache
def dyn_ecr() -> pd.DataFrame:
    """Dated dynasty rankings: dsf = superflex, do = one quarterback, drk = rookies only."""
    f = CACHE / "ecr_dynasty.parquet"
    if not f.exists():
        d = pd.read_parquet(RAW / "dp/db_fpecr.parquet", columns=["page_type", "player", "id", "pos", "ecr", "sd", "ecr_type", "scrape_date"])
        d = d[(d.ecr_type.eq("dsf") & d.page_type.eq("dynasty-op")) | (d.ecr_type.eq("do") & d.page_type.eq("dynasty-overall")) | (d.ecr_type.eq("drk") & d.page_type.eq("dynasty-rk"))].copy()
        m = id_maps()
        d["pid"] = d.id.astype(str).str.replace(r"\.0$", "", regex=True).map(m["fp"])
        miss = d.pid.isna()
        d.loc[miss, "pid"] = [(m["name"].get((norm(n), p)) or [None])[-1] for n, p in zip(d.player[miss], d.pos[miss])]
        d["scrape_date"] = pd.to_datetime(d.scrape_date)
        d[d.pid.notna() & d.pos.isin(OFF)].to_parquet(f)
    return pd.read_parquet(f)


def asof(kind: str, date, max_age_days=MAX_AGE_DAYS) -> pd.DataFrame:
    """Latest ranking strictly before `date`, re-ranked 1..n over the four offensive positions."""
    d = dyn_ecr()
    d = d[(d.ecr_type == kind) & (d.scrape_date < pd.Timestamp(date))]
    last = d.scrape_date.max()
    if pd.isna(last) or (pd.Timestamp(date) - last).days > max_age_days:
        raise LookupError(f"no {kind} ranking within {max_age_days} days before {date}")
    d = d[d.scrape_date == last].sort_values("ecr", kind="stable").drop_duplicates("pid").set_index("pid")
    d["rank"] = np.arange(1, len(d) + 1.0)
    return d


@lru_cache
def births() -> pd.Series:
    b = pd.to_datetime(players().birth, errors="coerce")
    return b.fillna(pd.to_datetime(crosswalk().birthdate.reindex(b.index), errors="coerce"))


@lru_cache
def production(year: int, key="dynasty") -> pd.DataFrame:
    """Season value above replacement, points, games."""
    w = weekly_stats()
    w = w[(w.season == year) & (w.week <= 17)]
    pts = score(w, SCORING[key])
    d = pd.DataFrame({"pid": w.pid.to_numpy(), "pts": pts.to_numpy(), "gp": w.gp.fillna(0).to_numpy() if "gp" in w else 1.0})
    d = d[d.gp > 0].groupby("pid").agg(pts=("pts", "sum"), gp=("gp", "sum"))
    d["pos"] = players().pos.reindex(d.index)
    d["ppg"] = d.pts / d.gp
    rep = {p: d[(d.pos == p) & (d.gp >= 8)].ppg.nlargest(k).iloc[-1] for p, k in REPL.items()}
    d["var"] = np.maximum(0.0, d.pts - d.pos.map(rep) * d.gp)
    return d


@lru_cache
def age_steps() -> pd.DataFrame:
    """Change in points per game from one season to the next, 2010 onward, by age (the app's own delta method and four-game rule)."""
    f = CACHE / "age_steps.parquet"
    if not f.exists():
        b = pd.read_parquet(RAW / "nflverse/players.parquet").drop_duplicates("gsis_id").set_index("gsis_id").birth_date
        b = pd.to_datetime(b, errors="coerce")
        rows = []
        for y in range(2010, 2026):
            d = tables.nflv_points(y, {**PPR, "rec": .5}).groupby("player_id").agg(pts=("pts", "sum"), g=("week", "nunique"), pos=("position", "first"))
            rows.append(d[d.g >= 4].assign(season=y, ppg=lambda x: x.pts / x.g).reset_index())
        a = pd.concat(rows)
        m = a.merge(a.assign(season=a.season - 1)[["player_id", "season", "ppg"]], on=["player_id", "season"], suffixes=("", "_next"))
        m["age"] = (pd.to_datetime(m.season.astype(str) + "-09-05") - m.player_id.map(b)).dt.days // 365.25
        m[m.age.notna() & m.pos.isin(OFF)].assign(step=lambda x: x.ppg_next - x.ppg)[["season", "pos", "age", "step"]].to_parquet(f)
    return pd.read_parquet(f)


def honest_curve(year: int) -> dict:
    """The same kind of age curve, using only steps completed before `year`."""
    d = age_steps()
    d = d[d.season + 1 < year]
    return {p: {int(a): float(v) for a, v in g.groupby("age").step.mean().items()} for p, g in d.groupby("pos")}


def app_values(year: int, key="dynasty", curve="shipped") -> pd.Series:
    """The shipped dynasty code, fed what it would have had before the season. Its age curve was fitted on 2021-2026, which flatters it;
    curve="honest" refits it on earlier seasons only, and curve="none" ignores age."""
    from ffdo.domain.constants import DYNASTY_AGE_CURVE
    from ffdo.domain.models import PlayerProfile, SeasonStatLine
    from ffdo.engine import dynasty_value, vor
    cfg, t = CFG[key], tables.build(key, year)["df"]
    ws = weekly_stats()
    h = ws[(ws.season < year) & (ws.season >= year - 5) & (ws.week <= 18) & (ws.gp.fillna(0) > 0)].groupby(["pid", "season"]).size()
    hist = {}
    for (p, s), g in h.items():
        hist.setdefault(p, []).append(SeasonStatLine(p, s, int(g), 17 if s >= 2021 else 16, {}))
    ages = {"shipped": DYNASTY_AGE_CURVE, "none": {}}.get(curve) if curve != "honest" else honest_curve(year)
    b = births()
    prof, val = {}, {}
    for p, r in t.iterrows():
        age = None if pd.isna(b[p]) else int((pd.Timestamp(DRAFT_DATE[year]) - b[p]).days // 365.25)
        prof[p] = PlayerProfile(p, p, "", r.pos, None, age, None, None, True)
        val[p] = dynasty_value.annuity_value(float(r.proj), prof[p], hist.get(p, ()), ages, current_season=year)
    if curve == "none":
        val = {p: float(x) for p, x in t.proj.items()}
    slots = ["QB"] + ["RB"] * 2 + ["WR"] * 3 + ["TE"] + ["FLEX"] * cfg.flex + ["SUPER_FLEX"]
    v = vor.compute(val, prof, SimpleNamespace(starting_slots=tuple(slots), num_teams=cfg.teams, roster_positions=tuple(slots + ["BN"] * cfg.bench)))
    return pd.Series({p: x.vor for p, x in v.items()})


def cohort(year: int, key="dynasty") -> pd.DataFrame:
    """One row per player ranked before `year`. Decision columns are dated before kickoff; y0, y1, y2 and next_rank are the future."""
    from data import asof_ecr
    m = asof("dsf", DRAFT_DATE[year])
    d = pd.DataFrame({"season": year, "pos": players().pos.reindex(m.index), "market": m["rank"]})
    d = d[d.pos.isin(OFF)]
    r = asof_ecr("rsf", DRAFT_DATE[year]).ecr
    d["redraft"] = r.reindex(d.index).rank(method="first").fillna(len(r) + 100.0)
    d["app"] = (-app_values(year, key).reindex(d.index).fillna(-1e6)).rank(method="first")
    for c in ("honest", "none"):
        d[f"app_{c}"] = (-app_values(year, key, c).reindex(d.index).fillna(-1e6)).rank(method="first")
    d["age"] = (pd.Timestamp(DRAFT_DATE[year]) - births().reindex(d.index)).dt.days / 365.25
    dy = pd.to_numeric(crosswalk().draft_year.reindex(d.index), errors="coerce")
    d["rookie"] = dy.eq(year)
    d["exp"] = year - dy
    for h in HORIZON:
        d[f"y{h}"] = production(year + h, key)["var"].reindex(d.index).fillna(0.0) if year + h <= 2026 else np.nan
    if year < 2026:
        n = asof("dsf", DRAFT_DATE[year + 1])["rank"]
        d["next_rank"] = n.reindex(d.index).fillna(400.0)
    return d.reset_index(names="pid")


def panel(key="dynasty", refresh=False) -> pd.DataFrame:
    f = CACHE / f"dynasty_panel_{key}.parquet"
    if refresh or not f.exists():
        pd.concat([cohort(y, key) for y in YEARS], ignore_index=True).to_parquet(f)
    return pd.read_parquet(f)


def swap_gain(p, measure, base="market", near=.12, top=200):
    """Trade offers at equal market price: take the player `measure` ranks higher instead of the other one. Average gain per swap, by season."""
    out = []
    for y, g in p.groupby("season"):
        g = g[g[base] <= top]
        x, r, m = np.log(g[base].to_numpy() + 5), np.log(g[measure].to_numpy() + 5), {h: g[f"y{h}"].to_numpy() for h in HORIZON}
        i, j = np.triu_indices(len(g), 1)
        ok = np.abs(x[i] - x[j]) <= near
        i, j = i[ok], j[ok]
        gap = np.abs(r[i] - r[j])
        cut = np.quantile(gap, .75)  # the clearest quarter of disagreements
        k = gap >= cut
        a, b = np.where(r[i] < r[j], i, j)[k], np.where(r[i] < r[j], j, i)[k]
        out.append({"season": y, "n": k.sum(), **{f"y{h}": (m[h][a] - m[h][b]).mean() for h in HORIZON},
                    "price later": (np.log(g.next_rank.to_numpy()[b] + 5) - np.log(g.next_rank.to_numpy()[a] + 5)).mean() if y < 2026 else np.nan})
    return pd.DataFrame(out).set_index("season")


def ms(s):
    s = s.dropna()
    return f"{s.mean():+6.1f} ±{s.std() / max(1, len(s)) ** .5:4.1f} ({(s > 0).sum()}/{len(s)})"


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    for key in ("dynasty", "dynasty_half"):
        p = panel(key, refresh=True)
        p["blend"] = np.exp(.5 * np.log(p.market + 5) + .5 * np.log(p.redraft + 5))
        p["blend app"] = np.exp(.5 * np.log(p.market + 5) + .5 * np.log(p.app + 5))
        p["youth"] = p.age
        p["veterans"] = -p.age + 60
        p["now, not later"] = np.exp(np.log(p.redraft + 5) - np.log(p.market + 5) + 4)
        print(f"\n===== {key}: {len(p)} player-seasons, {p.groupby('season').size().to_dict()}")
        print("average rank correlation with real value among the market's top 250 (this season, next, the one after, all three)")
        rows = {}
        for m in ("market", "redraft", "app", "app_honest", "app_none", "blend", "blend app"):
            rows[m] = {}
            for h, lab in ((("y0",), "this"), (("y1",), "next"), (("y2",), "third"), (("y0", "y1", "y2"), "all three")):
                c = []
                for y, g in p[p.market <= 250].groupby("season"):
                    v = g[list(h)].sum(axis=1, skipna=False)
                    if v.notna().all():
                        c.append(-g[m].corr(v, method="spearman"))
                rows[m][lab] = f"{np.mean(c):.3f} ({len(c)})"
        print(pd.DataFrame(rows).T.to_string())
        print("equal-price swaps: take the player each measure likes better (season value above replacement gained per swap)")
        t = {m: {c: ms(s) for c, s in swap_gain(p, m).drop(columns="n").items()} for m in ("redraft", "app", "app_honest", "app_none", "youth", "veterans", "now, not later")}
        print(pd.DataFrame(t).T.to_string())
