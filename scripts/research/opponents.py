"""How do the people in my leagues actually draft? Fits a pick model to every real snake draft archived.

    python scripts/research/opponents.py

Each pick is a multinomial choice among the available offensive players:
  utility = -ADP / (t0 + t1 * pick_no) + need[position, starters already filled?]
Compared by held-out log-likelihood per pick (leave one draft out) with the app's model (tau = 8, half-PPR ADP, no needs).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from data import OFF, RES, ffc, players, season_sleeper
from leagues import available, draft, espn_draft, espn_league, league

K = 60


def adp_series(season, kind):
    if kind == "ffc_half":
        d, _ = ffc("half-ppr", 12, season)
    elif kind == "ffc_ppr":
        d, _ = ffc("ppr", 12, season)
    else:
        s = season_sleeper(season)
        if kind not in s:
            return None
        s = s[kind]
        return s[s < 900]
    d = d[d.pid.notna()].drop_duplicates("pid")
    return d.set_index("pid").adp


def build(kind_of):
    """One record per real pick: arrays of ADP and position for the top-K available, chosen index, roster state."""
    pos = players().pos
    out = []
    drafts = [(n, s) for n, s in available() if draft(n, s)[0]["type"] == "snake" and s >= 2020]
    for n, s in drafts + [("espn", 2026)]:
        if n == "espn":
            lg, pk = espn_league(), espn_draft()
        else:
            lg, pk = league(n, s), draft(n, s)[1]
        if lg.n * 8 > len(pk):
            continue
        adp = adp_series(s, kind_of(lg))
        if adp is None:
            continue
        adp = adp[adp.index.map(lambda p: pos.get(p) in OFF)].sort_values()
        ded = {p: lg.starters.count(p) for p in OFF}
        flex = sum(x in ("FLEX", "WRRB_FLEX", "REC_FLEX") for x in lg.starters)
        idx_of, ids, vals, ps = {p: i for i, p in enumerate(adp.index)}, list(adp.index), adp.to_numpy(), np.array([OFF.index(pos[p]) for p in adp.index])
        gone, cnt = set(), {}
        n_off = 0
        for r in pk.sort_values("pick").itertuples():
            c = cnt.setdefault(r.rid, [0, 0, 0, 0])
            if pos.get(r.pid) in OFF and r.pid in adp.index:
                av = [i for i in range(len(ids)) if ids[i] not in gone][:K]
                j = idx_of[r.pid]
                n_off += 1
                if j in av:
                    # state: 0 dedicated open, 1 only flex open, 2 one bench body, 3 two or more bench bodies
                    fl = flex - sum(max(0, c[q] - ded[OFF[q]]) for q in (1, 2, 3))
                    st = []
                    for q in range(4):
                        extra = c[q] - ded[OFF[q]]
                        st.append(0 if extra < 0 else (1 if q and fl > 0 else (2 if extra < (1 if q in (0, 3) else 2) else 3)))
                    rounds_left = len(pk) // lg.n - r.round
                    out.append((f"{n}{s}", n_off, vals[av], ps[av], av.index(j), st, rounds_left))
            gone.add(r.pid)
            if pos.get(r.pid) in OFF:
                c[OFF.index(pos[r.pid])] += 1
    return out


def pack(recs):
    """Pad the pick records into arrays so the likelihood is one vectorised softmax."""
    n = len(recs)
    A, P, S = np.full((n, K), np.inf), np.zeros((n, K), int), np.zeros((n, K), int)
    J, N = np.zeros(n, int), np.zeros(n)
    for i, (_, k, a, p, j, st, _) in enumerate(recs):
        A[i, :len(a)], P[i, :len(a)], S[i, :len(a)], J[i], N[i] = a - a[0], p, np.array(st)[p], j, k
    return A, P, S, J, N


def nll(theta, data, needs=True, ridge=0.002, tau=None):
    A, P, S, J, N = data
    t = np.full(len(N), tau) if tau else np.exp(theta[0]) + np.exp(theta[1]) * N
    U = -A / t[:, None]
    if needs:
        B = np.zeros((4, 4))
        B[:, 1:] = theta[2:14].reshape(4, 3)
        U = U + B[P, S]
    m = U.max(1, keepdims=True)
    ll = U[np.arange(len(J)), J] - m[:, 0] - np.log(np.exp(U - m).sum(1))
    return -ll.mean() + (ridge * np.sum(theta[2:] ** 2) if needs else 0)


def fit(data, needs=True):
    x0 = np.r_[np.log(4.0), np.log(0.1), np.zeros(12)] if needs else np.array([np.log(4.0), np.log(0.1)])
    return minimize(nll, x0, args=(data, needs), method="L-BFGS-B").x


def evaluate(name, kind):
    recs = build(kind)
    names = sorted({r[0] for r in recs})
    cv = {"tau8": [], "spread": [], "needs": []}
    for h in names:
        tr, te = pack([r for r in recs if r[0] != h]), pack([r for r in recs if r[0] == h])
        n = len(te[3])
        cv["tau8"].append((nll(None, te, False, tau=8.0), n))
        cv["spread"].append((nll(fit(tr, False), te, False), n))
        cv["needs"].append((nll(fit(tr), te, ridge=0), n))
    w = {k: np.average([a for a, _ in v], weights=[b for _, b in v]) for k, v in cv.items()}
    better = sum(a[0] < b[0] for a, b in zip(cv["needs"], cv["tau8"]))
    D = pack(recs)
    return name, len(recs), len(names), w, better, fit(D, False), fit(D)


FORMAT = lambda lg: "adp_ppr" if lg.scoring.get("rec", 0) >= 1 else "adp_half_ppr"  # noqa: E731
SETS = {"app: half-PPR ADP": lambda lg: "adp_half_ppr", "format ADP": FORMAT,
        "FFC format ADP": lambda lg: "ffc_ppr" if lg.scoring.get("rec", 0) >= 1 else "ffc_half"}


def job(name):
    return evaluate(name, SETS[name])


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(3) as ex:
        res = list(ex.map(job, SETS))
    for name, n, d, w, better, sp, th in res:
        print(f"{name:20s} picks {n} drafts {d} | held-out nll/pick  tau=8: {w['tau8']:.3f}  fitted spread: {w['spread']:.3f}  + needs: {w['needs']:.3f}  (needs beats tau=8 in {better}/{d} drafts)")
        if name == "format ADP":
            print("  spread-only effective tau at pick 12/60/120:", [round(float(np.exp(sp[0]) + np.exp(sp[1]) * k), 1) for k in (12, 60, 120)])
            print("  with needs:  effective tau at pick 12/60/120:", [round(float(np.exp(th[0]) + np.exp(th[1]) * k), 1) for k in (12, 60, 120)])
            print(pd.DataFrame(th[2:].reshape(4, 3), index=OFF, columns=["only flex open", "1st bench tier", "2nd bench tier"]).round(2).to_string())
            (RES / "opponent_model.json").write_text(json.dumps({"t0": float(np.exp(th[0])), "t1": float(np.exp(th[1])), "need": th[2:].reshape(4, 3).tolist()}))
