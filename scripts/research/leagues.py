"""My real leagues, from the archived Sleeper and ESPN payloads."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
import pandas as pd

from data import RAW, fix_team, jload, players, score, weekly_stats, id_maps, norm, ESPN_POS, ESPN_TEAM

ME = {"pvegas": 8, "boomers": 2, "gdk": 1, "roomtemp": 9, "chopped": 1, "espn": 7}
FLEX = {"FLEX": ("RB", "WR", "TE"), "WRRB_FLEX": ("RB", "WR"), "REC_FLEX": ("WR", "TE"), "SUPER_FLEX": ("QB", "RB", "WR", "TE")}


@dataclass
class League:
    name: str
    season: int
    n: int
    slots: list[str]
    bench: int
    scoring: dict
    playoff_start: int
    playoff_teams: int
    median: bool
    users: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)

    @property
    def starters(self):
        return [s for s in self.slots if s not in ("BN", "IR", "TAXI")]


def available() -> list[tuple[str, int]]:
    out = []
    for d in sorted((RAW / "sleeper").iterdir()):
        if d.is_dir():
            for s in sorted(d.iterdir()):
                if s.name.isdigit() and len(s.name) == 4:
                    out.append((d.name, int(s.name)))
    return out


@lru_cache(maxsize=64)
def league(name: str, season: int) -> League:
    lg = jload(f"sleeper/{name}/{season}/league.json")
    s = lg["settings"]
    names = {u["user_id"]: u["display_name"] for u in jload(f"sleeper/{name}/{season}/users.json") or []}
    users = {r["roster_id"]: names.get(r["owner_id"], "?") for r in jload(f"sleeper/{name}/{season}/rosters.json")}
    rp = lg["roster_positions"]
    return League(name, season, lg["total_rosters"], rp, rp.count("BN"), lg["scoring_settings"],
                  s.get("playoff_week_start") or 15, s.get("playoff_teams") or 6, bool(s.get("league_average_match")), users, s)


@lru_cache(maxsize=64)
def matchups(name: str, season: int) -> pd.DataFrame:
    """One row per team-week: starters (slot-aligned), players, points, players_points, matchup_id."""
    rows = []
    for w in range(1, 19):
        for m in jload(f"sleeper/{name}/{season}/matchups_{w:02d}.json") or []:
            if m.get("players") is None:
                continue
            rows.append({"week": w, "rid": m["roster_id"], "mid": m.get("matchup_id"), "pts": m.get("points") or 0.0,
                         "starters": m.get("starters") or [], "players": m["players"], "pp": m.get("players_points") or {}})
    return pd.DataFrame(rows)


def transactions(name: str, season: int) -> pd.DataFrame:
    rows = []
    for w in range(1, 19):
        for t in jload(f"sleeper/{name}/{season}/transactions_{w:02d}.json") or []:
            rows.append({"week": w, "type": t["type"], "status": t["status"], "adds": t.get("adds") or {}, "drops": t.get("drops") or {},
                         "rids": t.get("roster_ids") or [], "bid": (t.get("settings") or {}).get("waiver_bid"), "ts": t.get("status_updated"),
                         "created": t.get("created"), "picks": t.get("draft_picks") or []})
    return pd.DataFrame(rows)


def draft(name: str, season: int, i: int = 0) -> tuple[dict, pd.DataFrame]:
    d = jload(f"sleeper/{name}/{season}/draft_{i}.json")
    rows = [{"pick": p["pick_no"], "round": p["round"], "slot": p["draft_slot"], "rid": p["roster_id"], "pid": p["player_id"],
             "pos": p["metadata"].get("position"), "amount": int(p["metadata"].get("amount") or 0), "keeper": bool(p.get("is_keeper")),
             "name": f"{p['metadata'].get('first_name')} {p['metadata'].get('last_name')}"}
            for p in jload(f"sleeper/{name}/{season}/draft_{i}_picks.json")]
    return d, pd.DataFrame(rows)


def points_table(scoring: dict, season: int) -> pd.DataFrame:
    """pid x week matrix of actual points under a league's scoring (0 if no stat line)."""
    w = weekly_stats()
    w = w[w.season == season]
    s = pd.DataFrame({"pid": w.pid, "week": w.week, "pts": score(w, scoring)})
    return s.pivot_table(index="pid", columns="week", values="pts", aggfunc="sum").reindex(columns=range(1, 19)).fillna(0.0)


def best_lineup(vals: dict[str, float], pos: dict[str, str], starters: list[str]) -> tuple[float, list[str]]:
    """Exact points-maximising lineup. Flex types nest (WR/TE < FLEX < SUPER_FLEX), so filling
    dedicated slots first and then flexes from narrowest to widest by highest value is optimal."""
    left = sorted(vals, key=lambda p: -vals[p])
    total, chosen = 0.0, []
    for s in sorted(starters, key=lambda s: len(FLEX.get(s, (s,)))):
        ok = FLEX.get(s, (s,))
        for p in left:
            if pos.get(p) in ok:
                total += vals[p]
                chosen.append(p)
                left.remove(p)
                break
    return total, chosen


# ---------------------------------------------------------------- ESPN league
ESPN_SLOT = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "DEF", 17: "K", 20: "BN", 21: "IR", 23: "FLEX"}


def _espn_pid(p) -> str | None:
    pos = ESPN_POS.get(p.get("defaultPositionId"))
    if pos == "DEF":
        return ESPN_TEAM.get(p.get("proTeamId"))
    m = id_maps()
    return m["espn"].get(str(p["id"])) or (m["name"].get((norm(p["fullName"]), pos)) or [None])[-1]


def espn_league() -> League:
    L = jload("espn/league.json")
    import sqlite3
    con = sqlite3.connect(RAW.parent / "db/ffdo_copy.db")
    sc = json.loads(con.execute("select scoring_settings from tracked_league where provider='espn'").fetchone()[0])
    con.close()
    # The app's ESPN scoring map is known to be incomplete for K/DEF; add the leagues' real values
    sc = {**sc, "rush_2pt": 2, "rec_2pt": 2, "pass_2pt": 2, "fgm_0_19": 3, "fgm_30_39": 3, "pts_allow_0": 5, "pts_allow_1_6": 4,
          "pts_allow_7_13": 3, "pts_allow_14_20": 1, "pts_allow_28_34": -1, "pts_allow_35p": -3, "def_kr_td": 0, "pr_td": 0, "st_td": 6}
    slots = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "DEF", "K"] + ["BN"] * 6
    return League("espn", 2026, 10, slots, 6, sc, 15, 6, False, {t["id"]: t.get("name") for t in L["teams"]}, L["settings"])


@lru_cache(maxsize=1)
def espn_matchups() -> pd.DataFrame:
    rows = []
    for w in range(1, 16):
        d = jload(f"espn/week_{w:02d}.json")
        for m in d["schedule"]:
            if m["matchupPeriodId"] != w:
                continue
            for side in ("home", "away"):
                t = m.get(side)
                if not t or not t.get("rosterForCurrentScoringPeriod"):
                    continue
                st, pl, pp, pj = [], [], {}, {}
                for e in t["rosterForCurrentScoringPeriod"]["entries"]:
                    p = e["playerPoolEntry"]["player"]
                    pid = _espn_pid(p)
                    if pid is None:
                        continue
                    pl.append(pid)
                    for s in p.get("stats", []):
                        if s.get("scoringPeriodId") == w and s["statSplitTypeId"] == 1:
                            (pp if s["statSourceId"] == 0 else pj)[pid] = s.get("appliedTotal", 0.0)
                    if e["lineupSlotId"] not in (20, 21):
                        st.append(pid)
                rows.append({"week": w, "rid": t["teamId"], "mid": m["id"] if m.get("away") else None, "pts": t.get("totalPoints", 0.0),
                             "starters": st, "players": pl, "pp": pp, "proj": pj})
    return pd.DataFrame(rows)


def espn_draft() -> pd.DataFrame:
    L = jload("espn/league.json")
    m = id_maps()
    names = {}
    for w in range(1, 16):
        for x in jload(f"espn/week_{w:02d}.json")["schedule"]:
            for side in ("home", "away"):
                for e in ((x.get(side) or {}).get("rosterForCurrentScoringPeriod") or {}).get("entries", []):
                    names[e["playerId"]] = e["playerPoolEntry"]["player"]
    for p in jload("espn_players/2026.json")["players"]:
        names.setdefault(p["player"]["id"], p["player"])
    rows = []
    for p in L["draftDetail"]["picks"]:
        pl = names.get(p["playerId"])
        rows.append({"pick": p["overallPickNumber"], "round": p["roundId"], "rid": p["teamId"], "pid": _espn_pid(pl) if pl else None,
                     "pos": ESPN_POS.get(pl["defaultPositionId"]) if pl else None, "name": pl["fullName"] if pl else str(p["playerId"]), "slot": p["roundPickNumber"] if p["roundId"] == 1 else 0})
    return pd.DataFrame(rows)


def espn_trades() -> list[dict]:
    m, out, seen = id_maps()["espn"], [], set()
    for w in range(1, 17):
        for t in (jload(f"espn/tx_{w:02d}.json") or {}).get("transactions", []):
            if t["type"] in ("TRADE_ACCEPT", "TRADE_UPHOLD") and t.get("status", "EXECUTED") == "EXECUTED" and t.get("items"):
                key = tuple(sorted((i["playerId"], i["toTeamId"]) for i in t["items"] if i["type"] == "TRADE"))
                if key and key not in seen:
                    seen.add(key)
                    out.append({"week": w, "adds": {m.get(str(i["playerId"])): i["toTeamId"] for i in t["items"] if i["type"] == "TRADE"}})
    return out


@lru_cache(maxsize=64)
def projections_table(scoring_key: str, season: int) -> pd.DataFrame:
    """Mean of Sleeper/Rotowire and ESPN weekly projections in league scoring, pid x week. 0 = not projected (bye/out)."""
    from data import espn_proj, weekly_proj
    scoring = json.loads(scoring_key)
    a = weekly_proj()
    a = a[a.season == season]
    A = pd.DataFrame({"pid": a.pid, "week": a.week, "v": score(a, scoring)}).pivot_table(index="pid", columns="week", values="v", aggfunc="max")
    e = espn_proj()
    e = e[(e.season == season) & (e.week > 0) & (e.source == "proj") & e.pid.notna() & e.pos.isin(["QB", "RB", "WR", "TE"])]
    E = pd.DataFrame({"pid": e.pid, "week": e.week, "v": score(e, scoring)}).pivot_table(index="pid", columns="week", values="v", aggfunc="max")
    idx = A.index.union(E.index)
    A = A.reindex(idx, columns=range(1, 19))
    E = E.reindex(idx, columns=range(1, 19))
    return A.where(A > 0).combine(E.where(E > 0), lambda x, y: pd.concat([x, y], axis=1).mean(axis=1)).fillna(0.0)


def proj_for(lg: League) -> pd.DataFrame:
    return projections_table(json.dumps(lg.scoring, sort_keys=True), lg.season)
