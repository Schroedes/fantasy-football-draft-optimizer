"""Snake-draft strategies scored on whole simulated seasons."""
from __future__ import annotations

import numpy as np
import pandas as pd

import sim
from data import OFF
from tables import CFG, build

from data import RES as DATA_OUT  # noqa: E402

TOOL_BENCH = np.array([.15, .15, .15, .15])
CAPS = np.array([2, 7, 7, 2])


def replacement(points, pos, cfg, depth="starters"):
    """Points of the first player left out. 'starters' = the app's rule (every starting slot filled league-wide).
    'rostered' = first player outside every roster (starters + benches split by how benches are really used)."""
    order = {q: np.sort(points[pos == q])[::-1] for q in range(4)}
    cur = {q: cfg.ded[q] * cfg.teams for q in range(4)}
    for _ in range(cfg.flex * cfg.teams):
        q = max((1, 2, 3), key=lambda z: order[z][cur[z]] if cur[z] < len(order[z]) else -1)
        cur[q] += 1
    if depth == "rostered":
        share = np.array([.13, .38, .38, .11])
        for q in range(4):
            cur[q] += int(round(share[q] * cfg.bench * cfg.teams))
    elif depth == "mid":
        share = np.array([.13, .38, .38, .11])
        for q in range(4):
            cur[q] += int(round(.5 * share[q] * cfg.bench * cfg.teams))
    return np.array([order[q][min(cur[q], len(order[q]) - 1)] for q in range(4)])


def engine_vor(points, tab, cfg):
    """VOR from the app's own engine, so 'the current tool' is the shipped code and not a paraphrase."""
    from types import SimpleNamespace

    from ffdo.domain.models import PlayerProfile
    from ffdo.engine import vor
    slots = ["QB"] * cfg.ded[0] + ["RB"] * cfg.ded[1] + ["WR"] * cfg.ded[2] + ["TE"] * cfg.ded[3] + ["FLEX"] * cfg.flex
    lg = SimpleNamespace(starting_slots=tuple(slots), num_teams=cfg.teams, roster_positions=tuple(slots + ["BN"] * cfg.bench))
    ids = list(tab["df"].index)
    import inspect
    fields = {k: None for k in inspect.signature(PlayerProfile).parameters}
    prof = {i: PlayerProfile(**{**fields, "player_id": i, "first_name": i, "last_name": "", "position": OFF[p]}) for i, p in zip(ids, tab["pos"])}
    v = vor.compute(dict(zip(ids, points)), prof, lg)
    return np.array([v[i].vor for i in ids])


def truth_mix(w):
    """Expected points if projections deserve weight w and the market curve 1-w."""
    return lambda t: w * .83 * t["df"].proj.to_numpy() + (1 - w) * t["df"].adp_pts.to_numpy()


def consensus(t):
    """Blend of the season's projection (shrunk to expected points) and the market curve."""
    d = t["df"]
    return (.83 * d.proj.to_numpy() + d.adp_pts.to_numpy()) / 2


def donors(key, seasons):
    """Pool of real player-seasons: (position, consensus rank) -> actual and projected weeks."""
    out = []
    for y in seasons:
        t = build(key, y)
        c = consensus(t)
        for q in range(4):
            idx = np.where(t["pos"] == q)[0]
            idx = idx[np.argsort(-c[idx])]
            for r, i in enumerate(idx):
                out.append((q, r, y, t["act"][i], t["wp"][i], c[i]))
    return out


def outcome_draws(key, t, val, seasons, M=200, seed=5, know=.5):
    """X[i, m]: player i's season points in draw m, borrowed from a similarly ranked real player of another season and
    scaled to my value for i. D is what I would believe when setting lineups (half prior, half truth)."""
    rng = np.random.default_rng(seed)
    pool = donors(key, [s for s in seasons if s != t["season"]])
    X = np.zeros((len(val), M))
    for q in range(4):
        rk = np.array([d[1] for d in pool if d[0] == q])
        tot = np.array([d[3].sum() for d in pool if d[0] == q])
        idx = np.where(t["pos"] == q)[0]
        idx = idx[np.argsort(-val[idx])]
        for r, i in enumerate(idx):
            c = np.where(np.abs(rk - r) <= max(2, .15 * r))[0]
            x = tot[rng.choice(c, M)] if len(c) else np.zeros(M)
            mu = tot[c].mean() if len(c) else 1.0
            X[i] = x * (val[i] / mu if mu > 5 else 1.0)
    return X, know * X + (1 - know) * val[:, None]


def reprice(t, room):
    """Return the season table with the opponents drafting from another price list ('ffc' or 'ecr'), re-sorted by it."""
    if room == "adp":
        return t
    d = t["df"].copy()
    d["adp_slp"] = d.adp
    d["adp"] = d[room].fillna(260 + d.adp)
    o = np.argsort(d.adp.to_numpy(), kind="stable")
    return {**t, "df": d.iloc[o], "act": t["act"][o], "wp": t["wp"][o], "pos": t["pos"][o]}


class Lab:
    """Holds season tables and runs policies with common random numbers."""

    def __init__(self, key, seasons, reps=20, perms=60, opp_sd=2.5, adds=1, margin=1.0, seed0=1000, jitter=0.0, room="adp"):
        self.cfg, self.key, self.seasons = CFG[key], key, seasons
        self.tabs = {y: reprice(build(key, y), room) for y in seasons}
        self.t0, self.t1, self.need = sim.opponent_params()
        self.reps, self.perms, self.opp_sd, self.adds, self.margin, self.seed0, self.jitter = reps, perms, opp_sd, adds, margin, seed0, jitter
        self.L, self.repl = {}, {}
        for y, t in self.tabs.items():
            pre = t["df"].adp_pts.to_numpy() / 16.0
            self.L[y] = sim.ros_level(t["wp"], pre)
            self.repl[y] = replacement(t["df"].adp_pts.to_numpy(), t["pos"], self.cfg) / 16.0

    def run(self, policy, my_adds=None, my_margin=None, seasons=None):
        """policy(tab, cfg) -> dict(mode, val, bench_w, flex_w, look, caps). Returns a tidy frame."""
        c, out = self.cfg, []
        slots = np.tile(np.arange(c.teams), self.reps)
        seeds = np.repeat(np.arange(self.reps), c.teams) * 7919 + self.seed0
        for y in seasons or self.seasons:
            t = self.tabs[y]
            z = np.zeros((1, 1))
            p = {"mode": 1, "bench_w": TOOL_BENCH, "flex_w": .85, "look": 0.0, "caps": CAPS, "X": z, "D": z, "floor": np.zeros(4), "risk": 0.0, "madp": t["df"].adp.to_numpy(float), "mt": (self.t0, self.t1), "gap": 0, **policy(t, c)}
            r = sim.run(t["df"].adp.to_numpy(float), t["act"], t["wp"], t["pos"], self.L[y], c.teams, c.rounds, np.array(c.ded), c.flex, c.sf, self.need,
                        self.t0, self.t1, c.po_start - 1, c.median, seeds, slots, p["mode"], np.asarray(p["val"], float), np.asarray(p["bench_w"], float), p["flex_w"], p["look"],
                        np.asarray(p["caps"]), self.opp_sd, self.adds, self.margin, self.adds if my_adds is None else my_adds,
                        self.margin if my_margin is None else my_margin, self.repl[y], self.perms, self.jitter if p["mode"] > 0 else 0.0, p["X"], p["D"], p["floor"], p["risk"], p["madp"], p["mt"][0], p["mt"][1], p["gap"])
            d = pd.DataFrame(r, columns=["ppw", "playoff", "title", "wins", "lg_ppw", "adds"])
            d["season"], d["slot"], d["rep"] = (y if not isinstance(y, tuple) else y[1]), slots, seeds
            out.append(d)
        return pd.concat(out, ignore_index=True)


class SynthLab(Lab):
    """Preseason boards are real; outcomes are borrowed from similarly ranked real player-seasons. Every world is an
    independent season, so this measures STRUCTURE (baselines, bench, waiting) far more precisely than eight real
    seasons can. It cannot measure whether one source knows the players better: by construction nobody does."""

    def __init__(self, key, seasons, worlds=160, donor_seasons=None, seed=11, truth=None, **kw):
        super().__init__(key, seasons, reps=1, **kw)
        rng = np.random.default_rng(seed)
        pool = donors(key, donor_seasons or seasons)
        by = {q: [d for d in pool if d[0] == q] for q in range(4)}
        rk = {q: np.array([d[1] for d in by[q]]) for q in by}
        base, self.worlds = dict(self.tabs), []
        self.tabs, L, repl = {}, {}, {}
        for k in range(worlds):
            y = seasons[k % len(seasons)]
            t = base[y]
            c = (truth or consensus)(t)
            act, wp = np.zeros_like(t["act"]), np.zeros_like(t["wp"])
            for q in range(4):
                idx = np.where(t["pos"] == q)[0]
                idx = idx[np.argsort(-c[idx])]
                used = set()
                for r, i in enumerate(idx):
                    w = max(2, .15 * r)
                    cand = np.where(np.abs(rk[q] - r) <= w)[0]
                    cand = [z for z in cand if z not in used] or list(cand)
                    if not cand:
                        continue
                    z = cand[rng.integers(len(cand))]
                    used.add(z)
                    act[i], wp[i] = by[q][z][3], by[q][z][4]
            self.tabs[(y, k)] = {**t, "act": act, "wp": wp, "season": y}
            L[(y, k)] = sim.ros_level(wp, t["df"].adp_pts.to_numpy() / 16.0)
            repl[(y, k)] = self.repl[y]
        self.L, self.repl, self.seasons = L, repl, list(self.tabs)
        self._memo = {}

    def run(self, policy, **kw):
        memo = {}

        def once(t, c):  # preseason information is identical across worlds of one season
            if t["season"] not in memo:
                memo[t["season"]] = policy(t, c)
            return memo[t["season"]]
        return super().run(once, **kw)


def adp_policy(t, c):
    return {"mode": 0, "val": t["df"].adp.to_numpy()}


def ecr_policy(t, c):
    e = t["df"].ecr
    return {"mode": 0, "val": e.fillna(e.max() + t["df"].adp).to_numpy() if e.notna().any() else t["df"].adp.to_numpy()}


def vor_policy(value, depth="starters", bench=.15, flex_w=.85, look=0.0, app_wait=False):
    """Family of one-pass strategies: value source x replacement baseline x bench weight x cost-of-waiting."""
    def f(t, c):
        v = value(t)
        return {"mode": 2 if look else 1, "val": v - replacement(v, t["pos"], c, depth)[t["pos"]], "bench_w": np.full(4, bench) if np.isscalar(bench) else np.array(bench),
                "flex_w": flex_w, "look": look,
                # app_wait: the shipped cost-of-waiting assumptions (tau 8, half-PPR ADP, always a full round to wait)
                **({"madp": t["df"].adp_half.to_numpy(float), "mt": (8.0, 0.0), "gap": c.teams} if app_wait else {})}
    return f


def mc_policy(value, key, seasons, look=1.0, risk=0.0, know=.5, depth="rostered", M=120):
    def f(t, c):
        v = value(t)
        X, D = outcome_draws(key, t, v, seasons, M=M, know=know)
        return {"mode": 3, "val": v, "X": X, "D": D, "floor": replacement(v, t["pos"], c, depth), "look": look, "risk": risk}
    return f


def human(t, c):
    return {"mode": -1, "val": t["df"].adp.to_numpy()}


def tool(t, c, col="proj"):
    return {"mode": 1, "val": engine_vor(t["df"][col].to_numpy(), t, c)}


def summarize(res: dict[str, pd.DataFrame], base: str, metrics=("title", "playoff", "ppw")):
    """Season-clustered comparison with the base policy."""
    rows = []
    for k, d in res.items():
        r = {"policy": k}
        for m in metrics:
            a = d.groupby("season")[m].mean()
            diff = a - res[base].groupby("season")[m].mean()
            n = len(diff)
            r[m] = a.mean()
            r["d_" + m] = diff.mean()
            r["se_" + m] = diff.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan
            r["up_" + m] = f"{(diff > 0).sum()}/{n}"
        rows.append(r)
    return pd.DataFrame(rows).set_index("policy")


def market_vor(t, c, col="adp", ref=None):
    """Overall ADP expressed on the VOR scale: a - b*log(ADP), the line fitted through this season's own (ADP, VOR) cloud.
    Keeps the market's cross-position judgement, which a positional-rank curve throws away."""
    v = consensus(t) if ref is None else ref
    vor = v - replacement(v, t["pos"], c, "mid")[t["pos"]]
    a = t["df"][col].to_numpy(float)
    m = (a <= c.teams * c.rounds) & np.isfinite(a)
    b1, b0 = np.polyfit(np.log(a[m] + 6), vor[m], 1)
    return b0 + b1 * np.log(np.where(np.isfinite(a), a, 400.0) + 6)


def anchored(w, value=consensus, depth="mid", look=1.0, bench=.15, col="adp"):
    """w = weight on my own VOR, 1-w on the market's overall price; then cost of waiting on top."""
    def f(t, c):
        v = value(t)
        own = v - replacement(v, t["pos"], c, depth)[t["pos"]]
        return {"mode": 2 if look else 1, "val": w * own + (1 - w) * market_vor(t, c, col), "bench_w": np.full(4, bench), "flex_w": .85, "look": look}
    return f
