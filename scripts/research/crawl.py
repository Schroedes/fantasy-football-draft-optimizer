"""Find more leagues: my leaguemates' public Sleeper leagues, then their leaguemates' leagues.

    python scripts/research/crawl.py discover [minutes]      settings of every league found -> cache/pool.parquet
    python scripts/research/crawl.py older [minutes]         the same managers' 2019-2024 leagues, which adds seasons
    python scripts/research/crawl.py dynasty [minutes]       long-lived 12-team superflex dynasty leagues: week-1 rosters, offseason trades, drafts
    python scripts/research/crawl.py download [minutes]      history, drafts, rosters and moves of the picked leagues

Sleeper's API is public and read-only, and asks for under 1000 calls a minute; this stays near 500. PRIVACY: responses carry
usernames, league names and chat snippets. Only the fields in KEEP and slim() are ever written. User ids live in memory only.
"""
import gzip
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd

from data import CACHE, OFF, RAW, jload
from leagues import available

V1 = "https://api.sleeper.app/v1"
POOL = RAW / "pool"
RATE = float(os.environ.get("CRAWL_RATE", 8.5))  # calls per second, all threads together
client = httpx.Client(timeout=30, limits=httpx.Limits(max_connections=12))
_lock, _next, CALLS = threading.Lock(), [0.0], [0]


def get(path):
    """JSON, or None if missing. Shares one speed limit across threads."""
    for attempt in range(5):
        with _lock:
            now = time.monotonic()
            _next[0] = max(_next[0], now) + 1 / RATE
            wait = _next[0] - now
            CALLS[0] += 1
        time.sleep(wait)
        try:
            r = client.get(f"{V1}/{path}")
        except httpx.TransportError:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(5 * 2 ** attempt)
            continue
        return None
    return None


KEEP = ["type", "best_ball", "waiver_type", "waiver_budget", "playoff_teams", "playoff_week_start", "league_average_match", "max_keepers", "taxi_slots", "trade_deadline", "last_chopped_leg", "disable_trades", "disable_adds"]


def slim_league(x):
    s, sc = x.get("settings") or {}, x.get("scoring_settings") or {}
    return {"league_id": x["league_id"], "season": int(x["season"]), "status": x.get("status"), "teams": x.get("total_rosters"), "prev": x.get("previous_league_id"), "draft_id": x.get("draft_id"),
            "slots": ",".join(x.get("roster_positions") or []), "rec": sc.get("rec", 0.0), "pass_td": sc.get("pass_td", 4.0), "te_prem": sc.get("bonus_rec_te", 0.0) or 0.0,
            "scoring": json.dumps({k: v for k, v in sc.items() if isinstance(v, (int, float))}, sort_keys=True), **{k: s.get(k) for k in KEEP}}


def discover(minutes, years=(2026, 2025), out="pool.parquet"):
    stop = time.monotonic() + 60 * minutes
    owners = lambda rs: {o for r in rs or [] for o in [r.get("owner_id"), *(r.get("co_owners") or [])] if o}  # noqa: E731
    seen = set().union(*[owners(jload(f"sleeper/{n}/{y}/rosters.json")) for n, y in available()])
    mine = {jload(f"sleeper/{n}/{y}/league.json")["league_id"] for n, y in available()}
    L, frontier = {}, sorted(seen)
    for hop in (1, 2):
        def leagues_of(u, hop=hop):
            if time.monotonic() > stop:
                return None
            return [slim_league(x) for y in (years if hop == 2 or years[0] == 2026 else (2026, 2025, *years)) for x in get(f"user/{u}/leagues/nfl/{y}") or []]
        with ThreadPoolExecutor(12) as ex:
            res = list(ex.map(leagues_of, frontier))
        new = []
        for r in res:
            for x in r or []:
                if x["league_id"] not in L and x["league_id"] not in mine:
                    L[x["league_id"]] = {**x, "hop": hop}
                    new.append(x["league_id"])
        print(f"hop {hop}: asked about {sum(r is not None for r in res)} of {len(frontier)} managers, {len(new)} new leagues, {CALLS[0]} calls so far", flush=True)
        pd.DataFrame(L.values()).to_parquet(CACHE / out)
        if hop == 1:
            with ThreadPoolExecutor(12) as ex:
                found = set().union(*ex.map(lambda i: owners(get(f"league/{i}/rosters")), new))
            frontier = sorted(found - seen)
            seen |= found


def older(minutes):
    discover(minutes, tuple(range(2024, 2018, -1)), "pool_older.parquet")


def slim(kind, d):
    """Whitelist: roster numbers only, never who runs them."""
    if kind == "drafts":
        return [{"draft_id": x["draft_id"], "type": x.get("type"), "status": x.get("status"), "start": x.get("start_time"), "scoring": (x.get("metadata") or {}).get("scoring_type"),
                 "settings": {k: v for k, v in (x.get("settings") or {}).items() if isinstance(v, (int, float))}} for x in d or []]
    if kind == "picks":
        return [[x.get("pick_no"), x.get("round"), x.get("draft_slot"), x.get("roster_id"), x.get("player_id"), int((x.get("metadata") or {}).get("amount") or 0), bool(x.get("is_keeper"))] for x in d or []]
    if kind == "matchups":
        return [{"rid": x["roster_id"], "mid": x.get("matchup_id"), "pts": x.get("points") or 0.0, "starters": x.get("starters") or [], "players": x.get("players") or []} for x in d or []]
    return [{"type": x["type"], "status": x["status"], "adds": x.get("adds") or {}, "drops": x.get("drops") or {}, "rids": x.get("roster_ids") or [], "bid": (x.get("settings") or {}).get("waiver_bid"),
             "ts": x.get("status_updated"), "created": x.get("created"), "picks": len(x.get("draft_picks") or []), "faab": len(x.get("waiver_budget") or [])} for x in d or []]


def slim_trades(d):
    """Completed trades with the picks in them, by roster number: [season, round, original roster, from roster, to roster]."""
    return [{"ts": x.get("status_updated"), "rids": x.get("roster_ids") or [], "adds": x.get("adds") or {}, "faab": len(x.get("waiver_budget") or []),
             "picks": [[int(p["season"]), p["round"], p["roster_id"], p["previous_owner_id"], p["owner_id"]] for p in x.get("draft_picks") or []]}
            for x in d or [] if x.get("type") == "trade" and x.get("status") == "complete"]


def path(lid):
    return POOL / f"{lid}.json.gz"


def read(lid):
    return json.loads(gzip.decompress(path(lid).read_bytes()))


def fetch(lid, weekly, meta=None):
    """One league-season -> one file. Resumes: a finished file is never fetched again."""
    f = path(lid)
    old = read(lid) if f.exists() else None
    if old and (old["weekly"] or not weekly):
        return old
    if meta is None:
        x = get(f"league/{lid}")
        if not x or x.get("sport") != "nfl":
            return None
        meta = slim_league(x)
    o = old or {"league": meta, "weekly": False, "drafts": slim("drafts", get(f"league/{lid}/drafts"))}
    if not old:
        for d in o["drafts"][:2]:
            d["picks"] = slim("picks", get(f"draft/{d['draft_id']}/picks")) if d["status"] == "complete" else []
    if weekly:
        last = 15 if meta["season"] == 2026 else 17
        o["matchups"] = {w: slim("matchups", get(f"league/{lid}/matchups/{w}")) for w in range(1, last + 1)}
        o["tx"] = {w: slim("tx", get(f"league/{lid}/transactions/{w}")) for w in range(1, last + 1)}
        o["weekly"] = True
    POOL.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(o).encode()))
    tmp.replace(f)
    return o


def clean(meta):
    return {k: (None if isinstance(v, float) and v != v else v.item() if hasattr(v, "item") else v) for k, v in meta.items()}


def chain(row, weekly, stop):
    """A league and all its earlier seasons."""
    n, lid, meta = 0, row["league_id"], clean(row)
    while lid and lid != "0" and time.monotonic() < stop:
        o = fetch(lid, weekly, meta)
        if not o:
            break
        n, lid, meta = n + 1, o["league"]["prev"], None
    return n


def download(minutes):
    """Most useful first: every redraft and keeper draft, then Chopped, then FAAB redraft weeks, then deep dynasty leagues."""
    stop = time.monotonic() + 60 * minutes
    d = pd.read_parquet(CACHE / "pool.parquet")
    d = d[(d.best_ball != 1) & d.teams.between(8, 18) & d.status.isin(["in_season", "post_season", "complete"])]
    roots = d[~d.league_id.isin(set(d.prev.dropna()))]  # a 2025 league renewed in 2026 is reached through its successor

    def stage(name, jobs):
        with ThreadPoolExecutor(12) as ex:
            n = sum(ex.map(lambda j: j(), jobs))
        print(f"{name}: {n} league-seasons, {CALLS[0]} calls so far", flush=True)

    def go(rows, weekly):
        return [lambda r=r: chain(r, weekly, stop) for r in rows.to_dict("records")]
    stage("redraft and keeper drafts", go(roots[roots.type.isin([0, 1]) & (roots.teams <= 14)], False))
    stage("Chopped, every week", go(roots[roots.type == 3], True))
    have = [read(f.name[:-8]) for f in POOL.glob("*.json.gz")]
    c = [o for o in have if not o["weekly"] and o["league"]["type"] == 0 and o["league"]["waiver_type"] == 2 and o["league"]["season"] >= 2020 and o["league"]["best_ball"] != 1
         and 10 <= o["league"]["teams"] <= 12 and "SUPER_FLEX" not in o["league"]["slots"] and any(x.get("picks") for x in o["drafts"])]
    c.sort(key=lambda o: (not any(x["type"] == "auction" for x in o["drafts"]), o["league"]["league_id"]))
    stage("FAAB redraft, every week", [lambda o=o: int(time.monotonic() < stop and bool(fetch(o["league"]["league_id"], True, o["league"]))) for o in c[:260]])
    dy = roots[(roots.type == 2) & roots.teams.between(10, 12) & roots.prev.notna()].sort_values("league_id")  # low id = created early
    stage("dynasty, every week", go(dy.head(40), True))


def download_older(minutes):
    """Auctions first, then Chopped, then other redraft drafts from the older seasons."""
    stop = time.monotonic() + 60 * minutes
    d = pd.read_parquet(CACHE / "pool_older.parquet")
    have = {f.name[:-8] for f in POOL.glob("*.json.gz")}
    d = d[(d.best_ball != 1) & d.teams.between(8, 18) & (d.status == "complete") & ~d.league_id.isin(have) & d.season.between(2019, 2024)]
    for name, m, weekly in (("older Chopped", d.type == 3, True), ("older redraft and keeper drafts", d.type.isin([0, 1]) & (d.teams <= 14), False)):
        with ThreadPoolExecutor(12) as ex:
            n = sum(ex.map(lambda r, weekly=weekly: int(time.monotonic() < stop and bool(fetch(r["league_id"], weekly, clean(r)))), d[m].to_dict("records")))
        print(f"{name}: {n} league-seasons, {CALLS[0]} calls so far", flush=True)


DYN = RAW / "pool_dynasty"


def dynasty(minutes):
    """Leagues reaching back to 2022 or earlier, with every later season, so a traded pick can be followed to the player it became."""
    stop = time.monotonic() + 60 * minutes
    d = pd.concat([pd.read_parquet(CACHE / f"{n}.parquet") for n in ("pool", "pool_older")]).drop_duplicates("league_id")
    d = d[(d.type == 2) & (d.best_ball != 1) & (d.teams == 12) & d.slots.str.contains("SUPER_FLEX") & ~d.slots.str.contains("IDP|DL|LB|DB") & d.status.isin(["complete", "post_season", "in_season"])]
    prev = {r.league_id: r.prev for r in d.itertuples()}

    def root(i):
        while prev.get(i) in prev:
            i = prev[i]
        return i
    d["root"] = d.league_id.map(root)
    d = d[d.groupby("root").season.transform("min") <= 2022].sort_values(["root", "season"])
    print(f"{d.root.nunique()} leagues, {len(d)} seasons: {d.groupby('season').size().to_dict()}", flush=True)
    DYN.mkdir(parents=True, exist_ok=True)

    def one(row):
        f = DYN / f"{row['league_id']}.json.gz"
        if f.exists() or time.monotonic() > stop:
            return int(f.exists())
        i = row["league_id"]
        o = {"league": clean({k: v for k, v in row.items() if k != "hop"}), "drafts": slim("drafts", get(f"league/{i}/drafts"))}
        for x in o["drafts"][:3]:
            x["picks"] = slim("picks", get(f"draft/{x['draft_id']}/picks")) if x["status"] == "complete" else []
        o["week1"] = slim("matchups", get(f"league/{i}/matchups/1"))
        o["trades"] = slim_trades(get(f"league/{i}/transactions/1"))  # Sleeper files the whole offseason under week 1
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps(o).encode()))
        tmp.replace(f)
        return 1
    with ThreadPoolExecutor(12) as ex:
        print(f"dynasty: {sum(ex.map(one, d.to_dict('records')))} league-seasons, {CALLS[0]} calls", flush=True)


if __name__ == "__main__":
    t = time.time()
    {"discover": discover, "older": older, "download": download, "download_older": download_older, "dynasty": dynasty}[sys.argv[1]](float(sys.argv[2]) if len(sys.argv) > 2 else 15)
    print(f"{CALLS[0]} calls in {time.time() - t:.0f}s")
