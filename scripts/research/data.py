"""Shared loaders. Canonical player key everywhere is the Sleeper player_id (str).

`asof_*` loaders return only values whose timestamp precedes the decision date and
raise if asked for something later; tests/test_no_leaks.py holds them to that.
"""
from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "data" / "research"
RAW = RES / "raw"
CACHE = RES / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
OFF = ("QB", "RB", "WR", "TE")
SKILL = OFF + ("K", "DEF")
SEASON_START = {2018: "2018-09-06", 2019: "2019-09-05", 2020: "2020-09-10", 2021: "2021-09-09", 2022: "2022-09-08",
                2023: "2023-09-07", 2024: "2024-09-05", 2025: "2025-09-04", 2026: "2026-09-09"}
HALF = {"pass_yd": .04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2, "rush_yd": .1, "rush_td": 6, "rush_2pt": 2,
        "rec": .5, "rec_yd": .1, "rec_td": 6, "rec_2pt": 2, "fum_lost": -2, "st_td": 6}
PPR = {**HALF, "rec": 1.0}


def jload(rel: str):
    p = RAW / rel
    if not p.name.endswith(".gz"):
        p = p.with_name(p.name + ".gz")
    return json.loads(gzip.decompress(p.read_bytes()))


def norm(name: str) -> str:
    s = re.sub(r"[^a-z ]", "", str(name).lower().replace("-", " ").replace(".", ""))
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


@lru_cache
def players() -> pd.DataFrame:
    rows = []
    for pid, p in jload("sleeper/players.json").items():
        pos = p.get("position")
        if pos == "FB":
            pos = "RB"
        rows.append((pid, p.get("full_name") or f"{p.get('first_name')} {p.get('last_name')}", pos, p.get("team"),
                     p.get("birth_date"), p.get("years_exp"), str(p.get("espn_id") or ""), (p.get("gsis_id") or "").strip()))
    df = pd.DataFrame(rows, columns=["pid", "name", "pos", "team_now", "birth", "exp_now", "espn_id", "gsis_id"]).set_index("pid")
    df.loc["12530", "pos"] = "WR"  # Travis Hunter: listed DB, fantasy WR
    df["key"] = df.name.map(norm)
    return df


@lru_cache
def crosswalk() -> pd.DataFrame:
    """DynastyProcess id table, one row per sleeper_id."""
    d = pd.read_csv(RAW / "dp/db_playerids.csv", dtype=str)
    d = d[d.sleeper_id.notna()].copy()
    d["sleeper_id"] = d.sleeper_id.str.replace(r"\.0$", "", regex=True)
    return d.drop_duplicates("sleeper_id").set_index("sleeper_id")


@lru_cache
def id_maps() -> dict[str, dict[str, str]]:
    cw, pl = crosswalk(), players()
    out = {}
    for col, key in (("fantasypros_id", "fp"), ("espn_id", "espn"), ("gsis_id", "gsis"), ("pfr_id", "pfr")):
        s = cw[col].dropna().str.replace(r"\.0$", "", regex=True)
        out[key] = {v: k for k, v in s.items()}
    for pid, r in pl.iterrows():
        if r.espn_id:
            out["espn"].setdefault(r.espn_id, pid)
        if r.gsis_id:
            out["gsis"].setdefault(r.gsis_id, pid)
    skill = pl[pl.pos.isin(SKILL)]
    nm = {}
    for pid, r in skill.iterrows():
        nm.setdefault((r.key, r.pos), []).append(pid)
    out["name"] = nm
    return out


TEAM_FIX = {"JAC": "JAX", "WSH": "WAS", "LA": "LAR", "OAK": "LV", "SD": "LAC", "STL": "LAR", "ARZ": "ARI", "BLT": "BAL", "CLV": "CLE", "HST": "HOU"}


def fix_team(t):
    return TEAM_FIX.get(t, t)


@lru_cache
def weekly_stats() -> pd.DataFrame:
    """One row per player-week actually recorded by Sleeper: index (season, week, pid), raw component stats."""
    f = CACHE / "weekly_stats.parquet"
    if not f.exists():
        pos = players().pos.to_dict()
        rows = []
        for yr in range(2018, 2027):
            for w in range(1, 19):
                try:
                    raw = jload(f"sleeper_stats/{yr}_{w:02d}.json")
                except FileNotFoundError:
                    continue
                for r in raw:
                    s = {k: v for k, v in (r.get("stats") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                         and not k.startswith(("pos_rank", "rank_", "adp"))}
                    if s and pos.get(r["player_id"]) in SKILL:
                        rows.append({"season": yr, "week": w, "pid": r["player_id"], "team": r.get("team"), "opp": r.get("opponent"), **s})
        pd.DataFrame(rows).to_parquet(f)
    return pd.read_parquet(f)


@lru_cache
def weekly_proj() -> pd.DataFrame:
    """Sleeper weekly projections. WARNING: last_modified is after the games; who is active may be known in advance."""
    f = CACHE / "weekly_proj.parquet"
    if not f.exists():
        pos = players().pos.to_dict()
        rows = []
        for yr in range(2018, 2027):
            for w in range(1, 19):
                for r in jload(f"sleeper_proj/{yr}_{w:02d}.json"):
                    s = {k: v for k, v in (r.get("stats") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool) and not k.startswith("adp")}
                    if len(s) > 1 and pos.get(r["player_id"]) in SKILL:
                        rows.append({"season": yr, "week": w, "pid": r["player_id"], "team": r.get("team"), "opp": r.get("opponent"),
                                     "company": r.get("company"), "lm": r.get("last_modified"), **s})
        pd.DataFrame(rows).to_parquet(f)
    return pd.read_parquet(f)


def score(df: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    out = np.zeros(len(df))
    for k, w in weights.items():
        if w and k in df.columns:
            out += np.nan_to_num(df[k].to_numpy(float)) * w
    return pd.Series(out, index=df.index)


@lru_cache
def ecr() -> pd.DataFrame:
    """FantasyPros consensus with scrape dates, sleeper ids attached."""
    f = CACHE / "ecr.parquet"
    if not f.exists():
        d = pd.read_parquet(RAW / "dp/db_fpecr.parquet",
                            columns=["fp_page", "page_type", "player", "id", "pos", "team", "ecr", "sd", "best", "worst", "ecr_type", "scrape_date", "mergename"])
        d = d[d.ecr_type.isin(["ro", "rp", "rsf", "bo", "wp", "wo", "wsf"])].copy()
        m = id_maps()
        d["pid"] = d.id.astype(str).str.replace(r"\.0$", "", regex=True).map(m["fp"])
        dst = d.pos == "DST"
        d.loc[dst, "pid"] = d.loc[dst, "team"].map(fix_team)
        miss = d.pid.isna()
        d.loc[miss, "pid"] = [(m["name"].get((norm(n), p)) or [None])[-1] for n, p in zip(d.player[miss], d.pos[miss])]
        d["pos"] = d.pos.replace("DST", "DEF")
        d["scrape_date"] = pd.to_datetime(d.scrape_date)
        d.to_parquet(f)
    return pd.read_parquet(f)


def asof_ecr(ecr_type: str, date: str, max_age_days: int = 14) -> pd.DataFrame:
    """Latest scrape strictly before `date`."""
    d = ecr()
    if ecr_type == "ro":  # by page: two August 2020 scrapes are mislabelled dynasty/weekly pages
        d = d[d.page_type.isin(["redraft-overall", "redraft-offense"]) & (d.ecr_type == "ro")]
    else:
        d = d[d.ecr_type == ecr_type]
    d = d[d.scrape_date < pd.Timestamp(date)]
    last = d.scrape_date.max()
    if pd.isna(last) or (pd.Timestamp(date) - last).days > max_age_days:
        raise LookupError(f"no {ecr_type} scrape within {max_age_days}d before {date}")
    d = d[(d.scrape_date == last) & d.pid.notna()]
    return d.sort_values("ecr").drop_duplicates("pid").set_index("pid")


@lru_cache
def season_sleeper(season: int) -> pd.DataFrame:
    rows = {}
    for r in jload(f"sleeper_proj/season_{season}.json"):
        rows[r["player_id"]] = {k: v for k, v in (r.get("stats") or {}).items() if isinstance(v, (int, float))}
    return pd.DataFrame.from_dict(rows, orient="index")


def ffc(fmt: str, teams: int, season: int) -> tuple[pd.DataFrame, dict]:
    d = jload(f"ffc/{fmt}_{teams}_{season}.json")
    m = id_maps()["name"]
    pl = players()
    rows = []
    for p in d.get("players", []):
        pos = {"PK": "K", "DEF": "DEF"}.get(p["position"], p["position"])
        pid = fix_team(p["team"]) if pos == "DEF" else None
        if pid is None:
            c = m.get((norm(p["name"]), pos)) or []
            if len(c) > 1:
                c = sorted(c, key=lambda x: (fix_team(p["team"]) != pl.team_now.get(x), -int(x) if x.isdigit() else 0))
            pid = c[0] if c else None
        rows.append((pid, p["name"], pos, p["adp"], p["stdev"], p["times_drafted"], p["high"], p["low"]))
    return pd.DataFrame(rows, columns=["pid", "name", "pos", "adp", "sd", "n", "hi", "lo"]), d.get("meta", {})


# ESPN stat ids -> Sleeper component names (offence only; used to rescore ESPN projections)
ESPN_STATS = {"3": "pass_yd", "4": "pass_td", "19": "pass_2pt", "20": "pass_int", "24": "rush_yd", "25": "rush_td", "26": "rush_2pt",
              "42": "rec_yd", "43": "rec_td", "44": "rec_2pt", "53": "rec", "72": "fum_lost", "0": "pass_att", "1": "pass_cmp", "23": "rush_att",
              "58": "rec_tgt", "212": "rush_fd", "213": "rec_fd", "80": "fgm_0_39", "77": "fgm_40_49", "74": "fgm_50p", "86": "xpm", "85": "fgmiss",
              "88": "xpmiss", "99": "sack", "95": "int", "96": "fum_rec", "210": "gp"}
ESPN_POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF"}
ESPN_TEAM = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN", 11: "IND", 12: "KC", 13: "LV", 14: "LAR",
             15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ", 21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB",
             28: "WAS", 29: "CAR", 30: "JAX", 33: "BAL", 34: "HOU"}


@lru_cache
def espn_proj() -> pd.DataFrame:
    """ESPN projections and actuals, long: season, week (0 = season), source ('proj'|'act'), pid, components, applied (ESPN PPR)."""
    f = CACHE / "espn_proj.parquet"
    if not f.exists():
        m, rows = id_maps(), []
        for yr in range(2018, 2027):
            for p in jload(f"espn_players/{yr}.json")["players"]:
                pl = p["player"]
                pos = ESPN_POS.get(pl.get("defaultPositionId"))
                if pos is None:
                    continue
                pid = ESPN_TEAM.get(pl.get("proTeamId")) if pos == "DEF" else m["espn"].get(str(pl["id"]))
                if pid is None:
                    c = m["name"].get((norm(pl["fullName"]), pos)) or [None]
                    pid = c[-1]
                for s in pl.get("stats", []):
                    if s.get("seasonId") != yr or s["statSplitTypeId"] not in (0, 1):
                        continue
                    st = s.get("stats") or {}
                    rows.append({"season": yr, "week": s["scoringPeriodId"] if s["statSplitTypeId"] == 1 else 0,
                                 "source": "proj" if s["statSourceId"] == 1 else "act", "pid": pid, "name": pl["fullName"], "pos": pos,
                                 "applied": s.get("appliedTotal"), **{v: st[k] for k, v in ESPN_STATS.items() if k in st}})
        pd.DataFrame(rows).to_parquet(f)
    return pd.read_parquet(f)
