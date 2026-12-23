"""The arithmetic the conclusions rest on."""
from itertools import permutations

import numpy as np
import pytest

import sim
from data import OFF, players, weekly_stats
from exp_snake import BEST, POLICIES
from leagues import FLEX, best_lineup, league, matchups, points_table
from replay import World
from snake import Lab


@pytest.mark.parametrize("name", ["pvegas", "boomers", "gdk", "roomtemp", "chopped"])
def test_scoring_reproduces_sleeper(name):
    A, pos = points_table(league(name, 2026).scoring, 2026), players().pos
    n = bad = 0
    for r in matchups(name, 2026).query("week <= 15").itertuples():
        for p, v in r.pp.items():
            if pos.get(p) in OFF and p in A.index:
                n += 1
                bad += abs(A.loc[p, r.week] - v) > .05
    assert n > 1500 and bad / n < .003


def test_lineup_is_optimal_against_brute_force():
    rng = np.random.default_rng(0)
    st = ["QB", "RB", "WR", "FLEX", "SUPER_FLEX"]
    for _ in range(60):
        ids = [f"p{i}" for i in range(7)]
        pos = {p: OFF[rng.integers(4)] for p in ids}
        v = {p: float(rng.uniform(1, 30)) for p in ids}
        best = 0.0
        for c in permutations(ids, 5):
            best = max(best, sum(v[p] for p, s in zip(c, st) if pos[p] in FLEX.get(s, (s,))))
        assert best_lineup(v, pos, st)[0] == pytest.approx(best)


def test_same_seed_same_opponents():
    """Until my first pick differs, the room does exactly the same thing whatever my strategy."""
    lab = Lab("boomers", [2024], reps=1)
    t, c, z = lab.tabs[2024], lab.cfg, np.zeros((1, 1))
    adp = t["df"].adp.to_numpy(float)
    f = lambda val: sim.draft_one(adp, t["pos"], c.teams, c.rounds, np.array(c.ded), c.flex, lab.need, lab.t0, lab.t1, 9, 5, 1, val, np.full(4, .15), .85, 0., np.array([2, 7, 7, 2]), z, z, np.zeros(4), 0., adp, lab.t0, lab.t1, 0)  # noqa: E731
    a, b = f(t["df"].proj.to_numpy(float)), f(-adp)
    assert (a[:5, 0] == b[:5, 0]).all()
    assert len(set(a[:, :c.rounds].ravel())) == c.teams * c.rounds  # nobody drafted twice


def test_policy_runs_are_repeatable():
    lab = Lab("espn", [2024], reps=2, perms=5)
    assert lab.run(BEST).equals(lab.run(BEST))


def test_average_opponent_in_my_chair_wins_a_fair_share():
    """If the simulator favoured my seat for free, the 'average opponent' policy would beat 1 in 10 by a lot."""
    r = Lab("espn", list(range(2018, 2026)), reps=10, perms=20).run(POLICIES["average opponent"])
    assert .08 < r.title.mean() < .15


@pytest.mark.parametrize("key", ["pvegas", "boomers", "espn", "chopped"])
def test_replay_with_no_changes_is_what_really_happened(key):
    w = World(key)
    W, cut, _, _ = w.manage(w.snake("me", 0), "me")
    for k, r in enumerate(w.rids):
        for wk in range(7):
            if np.isfinite(W[wk, k]):
                assert W[wk, k] == pytest.approx(w.pts[r, wk])
    if key == "chopped":
        assert cut == 8


def test_replay_rosters_never_overlap():
    for key in ("boomers", "pvegas"):
        w = World(key)
        own = w.auction("new", 1, .08) if key == "pvegas" else w.snake("new", 1)
        p = [i for v in own.values() for i in v]
        assert len(p) == len(set(p)) and len(own[w.me]) == w.size


def test_weekly_stats_have_one_row_per_player_week():
    d = weekly_stats()
    assert not d.duplicated(["season", "week", "pid"]).any()


def test_boards_do_not_depend_on_hash_order():
    import os
    import subprocess
    import sys
    from pathlib import Path
    code = "import tables,hashlib;t=tables.build('espn',2024,refresh=True);print(hashlib.md5(','.join(t['df'].index).encode()).hexdigest())"
    out = {subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=Path(__file__).parents[1], env={**os.environ, "PYTHONHASHSEED": h}, capture_output=True, text=True).stdout for h in ("1", "2")}
    assert len(out) == 1 and out != {""}
