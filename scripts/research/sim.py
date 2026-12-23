"""Season simulator: draft -> weekly lineups -> waivers -> playoffs. Compiled with numba.

Common random numbers: every random draw is a hash of (seed, pick, player) or (seed, team, week), so two
strategies run with the same seed face the same opponents, the same waiver order and the same schedules.
Positions are coded 0 QB, 1 RB, 2 WR, 3 TE.
"""
from __future__ import annotations

import json

import numpy as np
from numba import njit, prange

from data import RES

W = 17


@njit(cache=True, inline="always")
def h01(a, b, c, d=0):
    """Deterministic uniform(0,1) from integers (splitmix64)."""
    x = np.uint64(a) * np.uint64(0x9E3779B97F4A7C15) ^ np.uint64(b + 1) * np.uint64(0xBF58476D1CE4E5B9) ^ np.uint64(c + 1) * np.uint64(0x94D049BB133111EB) ^ np.uint64(d + 1) * np.uint64(0xD6E8FEB86659FD93)
    x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    x = x ^ (x >> np.uint64(31))
    return (float(x >> np.uint64(11)) + 0.5) * 1.1102230246251565e-16


@njit(cache=True, inline="always")
def gumbel(a, b, c, d=0):
    return -np.log(-np.log(h01(a, b, c, d)))


@njit(cache=True, inline="always")
def normal(a, b, c, d=0):
    return np.sqrt(-2.0 * np.log(h01(a, b, c, d))) * np.cos(6.283185307179586 * h01(a, b, c, d + 77))


@njit(cache=True)
def slot_of(pick, T):
    r, k = pick // T, pick % T
    return k if r % 2 == 0 else T - 1 - k


@njit(cache=True)
def need_state(cnt, ded, flex, q):
    extra = cnt[q] - ded[q]
    if extra < 0:
        return 0
    if q > 0:
        used = 0
        for z in range(1, 4):
            if cnt[z] > ded[z]:
                used += cnt[z] - ded[z]
        if used < flex:
            return 1
    return 2 if extra < (1 if (q == 0 or q == 3) else 2) else 3


@njit(cache=True)
def opp_pick(adp, pos, taken, cnt, ded, flex, t0, t1, need, seed, pick, noise=1.0):
    """Calibrated human: ADP with a spread that grows through the draft, plus roster needs."""
    t = t0 + t1 * (pick + 1)
    best, bi, first, seen = -1e18, -1, -1.0, 0
    for i in range(len(adp)):  # adp is sorted ascending
        if taken[i]:
            continue
        if first < 0:
            first = adp[i]
        seen += 1
        if seen > 60:
            break
        q = pos[i]
        if cnt[q] >= (3 if q in (0, 3) else 8):
            continue
        u = -(adp[i] - first) / t + need[q, need_state(cnt, ded, flex, q)] + noise * gumbel(seed, pick, i)
        if u > best:
            best, bi = u, i
    return bi


@njit(cache=True)
def lineup(ros, n, val, pos, ded, flex, sf, chosen):
    """Points-maximising starters by val[]; writes indices into chosen, returns count. val<=0 never starts."""
    k = 0
    used = np.zeros(n, np.bool_)
    for q in range(4):
        for _ in range(ded[q]):
            b, bi = 0.0, -1
            for j in range(n):
                p = ros[j]
                if not used[j] and pos[p] == q and val[p] > b:
                    b, bi = val[p], j
            if bi >= 0:
                used[bi] = True
                chosen[k] = ros[bi]
                k += 1
    for s in range(flex + sf):
        b, bi = 0.0, -1
        for j in range(n):
            p = ros[j]
            if not used[j] and (s >= flex or pos[p] > 0) and val[p] > b:
                b, bi = val[p], j
        if bi >= 0:
            used[bi] = True
            chosen[k] = ros[bi]
            k += 1
    return k


@njit(cache=True)
def survival_weights(adp, taken, pick, k, t0, t1):
    """Rate for each player so that P(still there after k opponent picks) = exp(-rate); expected number taken equals k."""
    N = len(adp)
    ew = np.zeros(N)
    if k <= 0:
        return ew
    t = t0 + t1 * (pick + 1 + k * .5)
    first = 1e18
    for i in range(N):
        if not taken[i] and adp[i] < first:
            first = adp[i]
    for i in range(N):
        if not taken[i]:
            ew[i] = np.exp(-(adp[i] - first) / t)
    lo, hi = 0.0, 1e4
    for _ in range(40):
        m = .5 * (lo + hi)
        s = 0.0
        for i in range(N):
            if ew[i] > 0:
                s += 1 - np.exp(-m * ew[i])
        if s > k:
            hi = m
        else:
            lo = m
    return ew * lo


@njit(cache=True)
def my_pick(mode, val, bench_w, flex_w, madp, pos, taken, cnt, ded, flex, mt0, mt1, gap, pick, next_pick, look, caps, picks_left):
    """mode 0: lowest val-as-rank (market order) with caps. mode 1: value * need weight. mode 2: value * weight minus what
    I still expect to get at the position at my next pick (look = weight on that). Returns player index."""
    N = len(madp)
    w = np.zeros(4)
    must = 0
    for q in range(4):
        st = need_state(cnt, ded, flex, q)
        w[q] = 1.0 if st == 0 else (flex_w if st == 1 else (bench_w[q] if st == 2 else bench_w[q] * 0.5))
        if cnt[q] >= caps[q]:
            w[q] = 0.0
        must += max(0, ded[q] - cnt[q])
    forced = must >= picks_left
    # expected best remaining per position at my next pick, from approximate survival under the opponent model
    enext = np.zeros(4)
    if mode == 2 and next_pick > pick + 1:
        rate = survival_weights(madp, taken, pick, gap if gap > 0 else next_pick - pick - 1, mt0, mt1)
        for q in range(4):
            none = 1.0
            # iterate players at q by val descending
            seen = np.zeros(N, np.bool_)
            for _ in range(25):
                b, bi = -1e18, -1
                for i in range(N):
                    if not taken[i] and not seen[i] and pos[i] == q and val[i] > b:
                        b, bi = val[i], i
                if bi < 0:
                    break
                seen[bi] = True
                sv = np.exp(-rate[bi])
                enext[q] += none * sv * max(0.0, val[bi])
                none *= 1 - sv
                if none < 1e-3:
                    break
    best, bi = -1e18, -1
    for i in range(N):
        if taken[i]:
            continue
        q = pos[i]
        if w[q] <= 0 or (forced and cnt[q] >= ded[q]):
            continue
        if mode == 0:
            u = -val[i] - (0.0 if w[q] >= flex_w else (1 - w[q]) * 30.0)
        elif mode == 1:
            u = val[i] * w[q]
        else:
            u = w[q] * (val[i] - look * enext[q])
        if u > best:
            best, bi = u, i
    return bi


@njit(cache=True)
def roster_value(R, n, X, D, pos, ded, flex, floor, m):
    """Season points of one roster in outcome draw m. Starters are chosen on D (what a manager would believe), paid on X;
    any slot can instead be filled from waivers at floor[pos]."""
    used = np.zeros(n, np.bool_)
    tot = 0.0
    for q in range(4):
        for _ in range(ded[q]):
            b, bi = floor[q], -1
            for j in range(n):
                if not used[j] and pos[R[j]] == q and D[R[j], m] > b:
                    b, bi = D[R[j], m], j
            if bi >= 0:
                used[bi] = True
                tot += X[R[bi], m]
            else:
                tot += floor[q]
    ff = max(floor[1], floor[2], floor[3])
    for _ in range(flex):
        b, bi = ff, -1
        for j in range(n):
            if not used[j] and pos[R[j]] > 0 and D[R[j], m] > b:
                b, bi = D[R[j], m], j
        if bi >= 0:
            used[bi] = True
            tot += X[R[bi], m]
        else:
            tot += ff
    return tot


@njit(cache=True)
def my_pick_mc(val, X, D, floor, adp, pos, taken, R, n, cnt, ded, flex, t0, t1, pick, next_pick, look, caps, picks_left, depth, risk):
    """Pick the player who adds the most to simulated season results, net of what waiting would still get me.
    risk > 0 rewards adding upside (mean + risk * sd of the gain)."""
    M = X.shape[1]
    N = len(adp)
    rate = survival_weights(adp, taken, pick, next_pick - pick - 1, t0, t1)
    base = np.zeros(M)
    for m in range(M):
        base[m] = roster_value(R, n, X, D, pos, ded, flex, floor, m)
    must = 0
    for q in range(4):
        must += max(0, ded[q] - cnt[q])
    forced = must >= picks_left
    R2 = np.empty(n + 1, np.int64)
    R2[:n] = R[:n]
    best, bi = -1e18, -1
    for q in range(4):
        if cnt[q] >= caps[q] or (forced and cnt[q] >= ded[q]):
            continue
        seen = 0
        g, pi = np.zeros(depth), np.full(depth, -1, np.int64)
        done = np.zeros(N, np.bool_)
        for z in range(depth):
            b, c = -1e18, -1
            for i in range(N):
                if not taken[i] and not done[i] and pos[i] == q and val[i] > b:
                    b, c = val[i], i
            if c < 0:
                break
            done[c] = True
            R2[n] = c
            s, s2 = 0.0, 0.0
            for m in range(M):
                d = roster_value(R2, n + 1, X, D, pos, ded, flex, floor, m) - base[m]
                s += d
                s2 += d * d
            s /= M
            g[z] = s + risk * np.sqrt(max(0.0, s2 / M - s * s))
            pi[z] = c
            seen += 1
        # expected best gain still available at my next pick
        e, none = 0.0, 1.0
        for z in np.argsort(-g[:seen]):
            sv = np.exp(-rate[pi[z]])
            e += none * sv * max(0.0, g[z])
            none *= 1 - sv
        for z in range(seen):
            u = g[z] - look * e
            if u > best:
                best, bi = u, pi[z]
    return bi


@njit(cache=True)
def draft_one(adp, pos, T, rounds, ded, flex, need, t0, t1, seed, me, mode, val, bench_w, flex_w, look, caps, X, D, floor, risk, madp, mt0, mt1, gap):
    N = len(adp)
    taken = np.zeros(N, np.bool_)
    ros = np.full((T, rounds + 2), -1, np.int64)
    cnt = np.zeros((T, 4), np.int64)
    fill = np.zeros(T, np.int64)
    for pick in range(T * rounds):
        s = slot_of(pick, T)
        if s == me and mode >= 0:
            nxt = pick + 1
            while nxt < T * rounds and slot_of(nxt, T) != me:
                nxt += 1
            if mode == 3:
                i = my_pick_mc(val, X, D, floor, madp, pos, taken, ros[s], fill[s], cnt[s], ded, flex, mt0, mt1, pick, nxt, look, caps, rounds - fill[s], 6, risk)
            else:
                i = my_pick(mode, val, bench_w, flex_w, madp, pos, taken, cnt[s], ded, flex, mt0, mt1, gap, pick, nxt, look, caps, rounds - fill[s])
        else:
            i = opp_pick(adp, pos, taken, cnt[s], ded, flex, t0, t1, need, seed, pick)
        taken[i] = True
        ros[s, fill[s]] = i
        fill[s] += 1
        cnt[s, pos[i]] += 1
    return ros


@njit(cache=True)
def ros_level(wp, pre):
    """What a manager believes each player's weekly level is, before week w: preseason blended with current projections.
    Uses only projections for weeks <= w. A player projected zero (bye, out) keeps his last level, decaying while he stays out."""
    N = wp.shape[0]
    L = np.zeros((N, W))
    for i in range(N):
        last, out = pre[i], 0
        for w in range(W):
            if wp[i, w] > 0:
                last, out = (wp[i, w] if out > 0 or w == 0 else .5 * last + .5 * wp[i, w]), 0
            else:
                out += 1
            k = 4.0 / (4.0 + w)
            lev = k * pre[i] * (1.0 if out < 2 else .5) + (1 - k) * last
            L[i, w] = lev * (1.0 if out < 2 else (.65 if out < 4 else .35))
    return L


@njit(cache=True)
def season(ros0, act, wp, pos, L, T, ded, flex, sf, seed, opp_sd, my, adds, margin, my_adds, my_margin, repl, alive0):
    """Weekly scores [T, W]. All teams start their highest projected players (opponents see projections with error opp_sd)
    and may add free agents each week in random order. Never looks at act[] except to score."""
    N = len(pos)
    ros = ros0.copy()
    R = ros.shape[1]
    S = np.zeros((T, W))
    owned = np.zeros(N, np.bool_)
    for t in range(T):
        for j in range(R):
            if ros[t, j] >= 0:
                owned[ros[t, j]] = True
    ch = np.zeros(R, np.int64)
    v = np.zeros(N)
    buf = np.zeros(R, np.int64)
    nadd = np.zeros(T)
    for w in range(W):
        if w > 0:
            order = np.argsort(np.array([h01(seed, 500 + w, t) for t in range(T)]))
            for t in order:
                na, mg = (my_adds, my_margin) if t == my else (adds, margin)
                for _ in range(na):
                    # cover an empty starting spot this week first
                    n = 0
                    cn = np.zeros(4, np.int64)
                    for j in range(R):
                        if ros[t, j] >= 0:
                            buf[n] = ros[t, j]
                            n += 1
                            if wp[ros[t, j], w] > 0:
                                cn[pos[ros[t, j]]] += 1
                    hole = -1
                    for q in range(4):
                        if cn[q] < ded[q]:
                            hole = q
                    b, bi = -1e18, -1
                    for i in range(N):
                        if owned[i] or L[i, w] <= 0:
                            continue
                        if hole >= 0:
                            if pos[i] == hole and wp[i, w] > b:
                                b, bi = wp[i, w], i
                        else:
                            x = L[i, w] - repl[pos[i]]
                            if wp[i, w] > 0 and x > b:
                                b, bi = x, i
                    if bi < 0:
                        break
                    # drop: least valuable, never leaving a dedicated position uncovered
                    d, dj = 1e18, -1
                    tot = np.zeros(4, np.int64)
                    for j in range(R):
                        if ros[t, j] >= 0:
                            tot[pos[ros[t, j]]] += 1
                    for j in range(R):
                        p = ros[t, j]
                        if p < 0:
                            continue
                        q = pos[p]
                        if tot[q] <= ded[q] and q != pos[bi]:
                            continue
                        x = L[p, w] - repl[q]
                        if x < d:
                            d, dj = x, j
                    if dj < 0 or (hole < 0 and b < d + mg):
                        break
                    owned[ros[t, dj]] = False
                    ros[t, dj] = bi
                    owned[bi] = True
                    nadd[t] += 1
        for t in range(T):
            n = 0
            for j in range(R):
                p = ros[t, j]
                if p >= 0:
                    buf[n] = p
                    n += 1
                    v[p] = wp[p, w]
                    if v[p] > 0 and t != my and opp_sd > 0:
                        v[p] = max(.05, v[p] + opp_sd * normal(seed, 900 + w, p))
            k = lineup(buf, n, v, pos, ded, flex, sf, ch)
            for z in range(k):
                S[t, w] += act[ch[z], w]
    return S, nadd


@njit(cache=True)
def outcomes(S, T, reg, med, perms, seed, po=6):
    """Playoff and title frequencies per team, averaged over random schedules AND random orderings of the season's weeks.
    Shuffling weeks removes most of the luck of which week a team happened to erupt; the true order is perms=0."""
    P, C, Wn = np.zeros(T), np.zeros(T), np.zeros(T)
    np.random.seed(seed)
    nw = reg + 3
    reps = max(1, perms)
    for r in range(reps):
        wk = np.random.permutation(nw) if perms > 0 else np.arange(nw)
        win = np.zeros(T)
        for a in range(reg):
            w = wk[a]
            pr = np.random.permutation(T)
            for z in range(0, T - 1, 2):
                i, j = pr[z], pr[z + 1]
                if S[i, w] >= S[j, w]:
                    win[i] += 1
                else:
                    win[j] += 1
            if med:
                o = np.argsort(S[:, w])
                for z in range(T // 2, T):
                    win[o[z]] += 1
        key = np.zeros(T)
        for t in range(T):
            for a in range(reg):
                key[t] += S[t, wk[a]]
            key[t] = win[t] + key[t] * 1e-5
            Wn[t] += win[t]
        sd = np.argsort(-key)[:po]
        for z in range(po):
            P[sd[z]] += 1
        a, b, c = wk[reg], wk[reg + 1], wk[reg + 2]
        x = sd[2] if S[sd[2], a] >= S[sd[5], a] else sd[5]
        y = sd[3] if S[sd[3], a] >= S[sd[4], a] else sd[4]
        f1 = sd[0] if S[sd[0], b] >= S[y, b] else y
        f2 = sd[1] if S[sd[1], b] >= S[x, b] else x
        C[f1 if S[f1, c] >= S[f2, c] else f2] += 1
    return P / reps, C / reps, Wn / reps


@njit(cache=True)
def survival(S, me, T):
    """Chopped: lowest score each week leaves. Returns weeks survived (0-based count) and 1.0 if last standing.
    Rosters of eliminated teams are not redistributed here (see chopped.py for that)."""
    alive = np.ones(T, np.bool_)
    for w in range(T - 1):
        b, bi = 1e18, -1
        for t in range(T):
            if alive[t] and S[t, w] < b:
                b, bi = S[t, w], t
        alive[bi] = False
        if bi == me:
            return float(w), 0.0
    return float(T - 1), 1.0


@njit(cache=True, parallel=True)
def run(adp, act, wp, pos, L, T, rounds, ded, flex, sf, need, t0, t1, reg, med, seeds, slots, mode, val, bench_w, flex_w, look, caps, opp_sd,
        adds, margin, my_adds, my_margin, repl, perms, jitter, X, D, floor, risk, madp, mt0, mt1, gap):
    """One row per (seed, slot): my PF per week, playoff prob, title prob, wins, league-mean PF per week, my adds."""
    M = len(seeds)
    out = np.zeros((M, 6))
    for m in prange(M):
        me = slots[m]
        vv = val.copy()
        if jitter > 0:  # smooths results over small changes in my own numbers, so no conclusion hangs on one player
            for i in range(len(vv)):
                vv[i] += jitter * normal(seeds[m], 3000, i)
        ros = draft_one(adp, pos, T, rounds, ded, flex, need, t0, t1, seeds[m], me, mode, vv, bench_w, flex_w, look, caps, X, D, floor, risk, madp, mt0, mt1, gap)
        S, na = season(ros[:, :rounds], act, wp, pos, L, T, ded, flex, sf, seeds[m], opp_sd, me, adds, margin, my_adds, my_margin, repl, 0)
        P, C, Wn = outcomes(S, T, reg, med, perms, seeds[m])
        out[m, 0] = S[me, :reg + 3].mean()
        out[m, 1], out[m, 2], out[m, 3] = P[me], C[me], Wn[me]
        out[m, 4] = S[:, :reg + 3].mean()
        out[m, 5] = na[me]
    return out


def opponent_params():
    d = json.loads((RES / "opponent_model.json").read_text())
    need = np.zeros((4, 4))
    need[:, 1:] = np.array(d["need"])
    return d["t0"], d["t1"], need
