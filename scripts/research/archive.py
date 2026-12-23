"""Download and timestamp every raw input the research uses.

    python scripts/research/archive.py [sleeper|projections|ffc|nflverse|dynastyprocess|espn|all]

Everything lands under data/research/raw (git-ignored) with one line per file in
manifest.jsonl: url, capture time (UTC), bytes, sha256, HTTP Last-Modified. Files
already present are kept, so a re-run only fills gaps; pass --refresh to refetch.

ESPN cookies are read from the live database (read-only) into memory only. They
are never written to disk, logged, or included in the manifest.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "research" / "raw"
LIVE_DB = Path(os.environ.get("FFDO_DB", ROOT / "data" / "ffdo.db"))  # set FFDO_DB when running from a worktree
V1 = "https://api.sleeper.app/v1"
PROJ = "https://api.sleeper.app/projections/nfl"
STATS = "https://api.sleeper.app/stats/nfl"
LEAGUES_2026 = {
    "chopped": "1389375982783180800", "boomers": "1389361763576733696",
    "pvegas": "1315881559957458944", "gdk": "1312210128811872256",
    "roomtemp": "1312145369592766464",
}
POS = "".join(f"&position[]={p}" for p in ("QB", "RB", "WR", "TE", "K", "DEF"))
client = httpx.Client(timeout=120, follow_redirects=True)
REFRESH = False


def save(rel: str, url: str, headers=None, log_url: str | None = None, optional=False):
    """Fetch url to RAW/rel(.gz for json). Returns parsed JSON for .json, else the path."""
    is_json = rel.endswith(".json")
    path = RAW / (rel + ".gz" if is_json else rel)
    if not path.exists() or REFRESH:
        for attempt in range(5):
            try:
                r = client.get(url, headers=headers)
                if r.status_code == 429 or r.status_code >= 500:
                    raise httpx.TransportError(str(r.status_code))
                break
            except httpx.TransportError:
                time.sleep(2 ** attempt)
        else:
            print("GAVE UP", log_url or url)
            return None
        if r.status_code != 200:
            print(r.status_code, log_url or url)
            if optional:
                return None
            r.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(r.content) if is_json else r.content)
        with open(RAW / "manifest.jsonl", "a") as f:
            f.write(json.dumps({
                "file": path.relative_to(RAW).as_posix(), "url": log_url or url,
                "captured_at": datetime.now(UTC).isoformat(), "bytes": len(r.content),
                "sha256": hashlib.sha256(r.content).hexdigest(),
                "http_last_modified": r.headers.get("last-modified")}) + "\n")
    if is_json:
        return json.loads(gzip.decompress(path.read_bytes()))
    return path


def sleeper():
    save("sleeper/state.json", f"{V1}/state/nfl")
    save("sleeper/players.json", f"{V1}/players/nfl")
    for name, lid in LEAGUES_2026.items():
        while lid and lid != "0":
            lg = save(f"sleeper/{name}/{lid}/league.json", f"{V1}/league/{lid}")
            d = f"sleeper/{name}/{lg['season']}"
            save(f"{d}/league.json", f"{V1}/league/{lid}")
            for part in ("users", "rosters", "winners_bracket", "losers_bracket", "traded_picks"):
                save(f"{d}/{part}.json", f"{V1}/league/{lid}/{part}")
            for w in range(1, 19):
                save(f"{d}/matchups_{w:02d}.json", f"{V1}/league/{lid}/matchups/{w}")
                save(f"{d}/transactions_{w:02d}.json", f"{V1}/league/{lid}/transactions/{w}")
            for i, dr in enumerate(save(f"{d}/drafts.json", f"{V1}/league/{lid}/drafts") or []):
                save(f"{d}/draft_{i}.json", f"{V1}/draft/{dr['draft_id']}")
                save(f"{d}/draft_{i}_picks.json", f"{V1}/draft/{dr['draft_id']}/picks")
            print(name, lg["season"], lid, "prev", lg.get("previous_league_id"))
            lid = lg.get("previous_league_id")


def projections():
    for yr in range(2018, 2027):
        save(f"sleeper_proj/season_{yr}.json", f"{PROJ}/{yr}?season_type=regular{POS}")
        for w in range(1, 19):
            save(f"sleeper_proj/{yr}_{w:02d}.json", f"{PROJ}/{yr}/{w}?season_type=regular{POS}", optional=True)
            save(f"sleeper_stats/{yr}_{w:02d}.json", f"{STATS}/{yr}/{w}?season_type=regular{POS}", optional=True)
        print("projections", yr)


def ffc():
    for fmt in ("standard", "ppr", "half-ppr", "2qb", "dynasty", "rookie"):
        for teams in (8, 10, 12, 14):
            for yr in range(2010, 2027):
                save(f"ffc/{fmt}_{teams}_{yr}.json",
                     f"https://fantasyfootballcalculator.com/api/v1/adp/{fmt}?teams={teams}&year={yr}", optional=True)


NFLV = "https://github.com/nflverse/nflverse-data/releases/download"


def nflverse():
    save("nflverse/games.csv", "https://github.com/nflverse/nfldata/raw/master/data/games.csv")
    save("nflverse/players.parquet", f"{NFLV}/players/players.parquet", optional=True)
    for k in ("receiving", "rushing", "passing"):
        save(f"nflverse/ngs_{k}.parquet", f"{NFLV}/nextgen_stats/ngs_{k}.parquet", optional=True)
    for yr in range(2010, 2015):
        save(f"nflverse/stats_player_week_{yr}.parquet", f"{NFLV}/stats_player/stats_player_week_{yr}.parquet", optional=True)
    for yr in range(2015, 2027):
        for rel, tag in ((f"stats_player_week_{yr}", "stats_player"), (f"stats_team_week_{yr}", "stats_team"),
                         (f"injuries_{yr}", "injuries"), (f"snap_counts_{yr}", "snap_counts"),
                         (f"depth_charts_{yr}", "depth_charts"), (f"roster_weekly_{yr}", "weekly_rosters")):
            save(f"nflverse/{rel}.parquet", f"{NFLV}/{tag}/{rel}.parquet", optional=True)
        if yr >= 2018:
            for k in ("rec", "rush"):
                save(f"nflverse/pfr_{k}_{yr}.parquet", f"{NFLV}/pfr_advstats/advstats_week_{k}_{yr}.parquet", optional=True)
        save(f"nflverse/ep_weekly_{yr}.parquet",
             f"https://github.com/ffverse/ffopportunity/releases/download/latest-data/ep_weekly_{yr}.parquet", optional=True)
        print("nflverse", yr)


def dynastyprocess():
    base = "https://github.com/dynastyprocess/data/raw/master/files"
    save("dp/db_playerids.csv", f"{base}/db_playerids.csv")
    for ext in ("parquet", "csv.gz", "rds"):
        if save(f"dp/db_fpecr.{ext}", f"{base}/db_fpecr.{ext}", optional=True):
            break
    save("dp/db_fpecr_latest.csv", f"{base}/db_fpecr_latest.csv", optional=True)


def espn():
    from ffdo.ingest.espn.client import BASE, EspnClient, _USER_AGENT
    from ffdo.ingest.http import get_json_with_retry  # noqa: F401  (documents the shared retry path)
    con = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
    s2, swid = con.execute("select espn_s2, swid from provider_credential where provider='espn'").fetchone()
    con.close()
    ec = EspnClient(s2, swid)
    lid = "1882997948"

    def grab(rel, url):
        path = RAW / f"{rel}.json.gz"
        if path.exists() and not REFRESH:
            return json.loads(gzip.decompress(path.read_bytes()))
        try:
            data = ec.get_json(url)
        except Exception as exc:  # message carries status + url only, never the cookie header
            print("ESPN failed", rel, type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", ""))
            return None
        body = json.dumps(data).encode()
        path.parent.mkdir(parents=True, exist_ok=True)
        # member ids are the SWID half of the login cookie
        body = re.sub(rb"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}", b"{removed}", body)
        path.write_bytes(gzip.compress(body))
        with open(RAW / "manifest.jsonl", "a") as f:
            f.write(json.dumps({"file": path.relative_to(RAW).as_posix(), "url": url,
                                "captured_at": datetime.now(UTC).isoformat(), "bytes": len(body),
                                "sha256": hashlib.sha256(body).hexdigest(), "http_last_modified": None}) + "\n")
        return data

    b = f"{BASE}/seasons/2026/segments/0/leagues/{lid}"
    if grab("espn/league", f"{b}?view=mSettings&view=mTeam&view=mDraftDetail&view=mStandings&view=mMatchup") is not None:
        for w in range(1, 18):
            grab(f"espn/week_{w:02d}", f"{b}?scoringPeriodId={w}&view=mMatchupScore&view=mRoster&view=mBoxscore")
            grab(f"espn/tx_{w:02d}", f"{b}?scoringPeriodId={w}&view=mTransactions2")
    ec.close()

    # Public player pool: season projections (statSourceId 1) and actuals, no cookies.
    for yr in range(2018, 2027):
        flt = {"players": {"filterSlotIds": {"value": [0, 2, 4, 6, 16, 17]}, "limit": 1500,
                           "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}
        save(f"espn_players/{yr}.json", f"{BASE}/seasons/{yr}/segments/0/leaguedefaults/3?view=kona_player_info",
             headers={"User-Agent": _USER_AGENT, "X-Fantasy-Filter": json.dumps(flt)}, optional=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", nargs="?", default="all")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    REFRESH = a.refresh
    RAW.mkdir(parents=True, exist_ok=True)
    jobs = dict(sleeper=sleeper, projections=projections, ffc=ffc, nflverse=nflverse,
                dynastyprocess=dynastyprocess, espn=espn)
    for name in (jobs if a.what == "all" else [a.what]):
        jobs[name]()
