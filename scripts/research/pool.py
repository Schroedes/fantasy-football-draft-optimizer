"""Shared loader for the public leagues found by crawl.py."""
import json
from collections import Counter

import pandas as pd

import tables
from crawl import POOL, read
from data import OFF, players
from leagues import FLEX

IDP = ("DB", "LB", "DL", "IDP_FLEX", "CB", "S", "DE", "DT")


def leagues(kind=None, weekly=None):
    out = []
    for f in sorted(POOL.glob("*.json.gz")):
        o = read(f.name[:-8])
        if (kind is None or o["league"]["type"] in kind) and (weekly is None or o["weekly"] == weekly):
            out.append(o)
    return out


def shape(o):
    """Number of starters by position, flexes, superflexes, offensive bench. None if the format is not comparable."""
    s = o["league"]["slots"].split(",")
    n = Counter(s)
    if any(n[x] for x in IDP) or n["QB"] != 1 or n["SUPER_FLEX"]:
        return None
    fl = sum(n[x] for x in FLEX if x != "SUPER_FLEX")
    return tuple(n[p] for p in OFF), fl, max(0, n["BN"] - (n["K"] == 0) * 0)


def key(o):
    """Register the league's format with the season tables, rounding scoring to one of six families."""
    lg = o["league"]
    rec = min((0.0, .5, 1.0), key=lambda r: abs(r - lg["rec"]))
    td = 6 if lg["pass_td"] >= 5 else 4
    sc = f"pool{rec}_{td}"
    tables.SCORING[sc] = {**tables.PVEGAS, "rec": rec, "pass_td": td, "fum": 0, "fum_lost": -2}
    ded, fl, bn = shape(o)
    cfg = tables.Cfg(sc, lg["teams"], ded, fl, 0, bn, 15, False, rec == 1.0)
    tables.CFG[sc] = cfg
    return sc, cfg


def picks(o, kind):
    for d in o["drafts"]:
        if d["type"] == kind and d["status"] == "complete" and d.get("picks"):
            p = pd.DataFrame(d["picks"], columns=["pick", "round", "slot", "rid", "pid", "amount", "keeper"])
            if p.keeper.any() or p.rid.isna().any() or p.rid.nunique() != o["league"]["teams"]:
                return None
            p["pid"] = p.pid.astype(str)
            p["pos"] = p.pid.map(players().pos)
            return d, p.sort_values("pick")
    return None


def scoring(o):
    return json.loads(o["league"]["scoring"])


def as_league(o):
    from leagues import League
    lg = o["league"]
    s = lg["slots"].split(",")
    return League(lg["league_id"], lg["season"], lg["teams"], s, s.count("BN"), scoring(o), lg["playoff_week_start"] or 15, lg["playoff_teams"] or 6, bool(lg["league_average_match"]), {}, {"waiver_budget": lg["waiver_budget"]})


def as_matchups(o):
    return pd.DataFrame([{"week": int(w), "rid": m["rid"], "mid": m["mid"], "pts": m["pts"], "starters": m["starters"], "players": m["players"], "pp": {}} for w, g in o["matchups"].items() for m in g if m["players"]])


def as_transactions(o):
    return pd.DataFrame([{"week": int(w), **t} for w, g in o["tx"].items() for t in g], columns=["week", "type", "status", "adds", "drops", "rids", "bid", "ts", "created", "picks", "faab"])
