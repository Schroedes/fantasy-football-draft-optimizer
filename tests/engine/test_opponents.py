"""How opponents pick, held to the research's own code in scripts/research/sim.py."""
import ast
from pathlib import Path

import numpy as np
import pytest

from ffdo.domain.models import LeagueProfile
from ffdo.engine import opponents

BOOMERS = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "BN", "BN", "BN", "BN", "BN")
SIM = Path(__file__).parents[2] / "scripts/research/sim.py"
RESEARCH_NEED = np.array([[0, 0.0, -1.17, -1.51], [0, -.72, -.51, -1.08],
                          [0, -.5, -.45, -.95], [0, -1.03, -.96, -1.6]])


def _league(slots=BOOMERS, teams=12):
    return LeagueProfile(league_id="x", season=2026, num_teams=teams, roster_positions=slots,
                         scoring_settings={}, budget=None)


def research(*names):
    """The named functions of sim.py, without numba."""
    scope = {"np": np}
    for node in ast.parse(SIM.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            node.decorator_list = []
            exec(compile(ast.Module([node], type_ignores=[]), str(SIM), "exec"), scope)
    return [scope[name] for name in names]


def test_need_state_matches_the_research_for_every_small_roster():
    [theirs] = research("need_state")
    shape = opponents.roster_shape(_league())
    order = [shape.positions.index(p) for p in ("QB", "RB", "WR", "TE")]
    rng = np.random.default_rng(0)
    for row in rng.integers(0, 5, size=(200, 4)):
        counts = np.zeros((1, len(shape.positions)), int)
        counts[0, order] = row
        ours = opponents.need_state(counts, shape)[0, order]
        assert list(ours) == [theirs(row, np.array([1, 2, 2, 1]), 1, q) for q in range(4)], row


def test_a_second_quarterback_is_a_starter_in_superflex():
    shape = opponents.roster_shape(_league(("QB", "RB", "FLEX", "SUPER_FLEX", "BN")))
    qb = shape.positions.index("QB")

    def state(n):
        counts = np.zeros((1, len(shape.positions)), int)
        counts[0, qb] = n
        return opponents.need_state(counts, shape)[0, qb]

    # Two fill the QB and SUPER_FLEX spots, and FLEX takes no third.
    assert [state(n) for n in range(5)] == [0, 1, 2, 3, 3]


def test_survival_rates_match_the_research():
    [theirs] = research("survival_weights")
    rng = np.random.default_rng(1)
    adp = np.sort(rng.uniform(1, 200, 80))
    gone = rng.random((3, 80)) < 0.2
    ours = opponents.survival_rates(adp, gone, pick_no=30, picks=11)
    for row, taken in zip(ours, gone, strict=True):
        # The research counts picks from zero.
        assert row == pytest.approx(
            theirs(adp, taken, 29, 11, opponents.SPREAD_START, opponents.SPREAD_PER_PICK), abs=1e-6)
    assert (1 - np.exp(-ours)).sum(axis=1) == pytest.approx([11, 11, 11])


def _picks(pick_no, adp, positions, counts, sims=20000, slots=BOOMERS):
    shape = opponents.roster_shape(_league(slots))
    pos = np.array([shape.positions.index(p) for p in positions])
    row = np.array([counts.get(p, 0) for p in shape.positions])
    return opponents.room_picks(
        np.asarray(adp, float), pos, np.zeros((sims, len(adp)), bool),
        np.tile(row, (sims, 1)), pick_no, shape, np.random.default_rng(0))


def test_opponents_pick_with_the_fitted_odds():
    adp, positions = [10., 14., 20.], ["RB", "WR", "QB"]
    picked = _picks(12, adp, positions, {"RB": 2, "QB": 1})
    t = 1.87 + 0.127 * 12
    want = np.exp(-np.array(adp) / t + [-.72, 0, -1.17])
    assert np.bincount(picked, minlength=3) / len(picked) == pytest.approx(
        want / want.sum(), abs=0.015)


def test_opponents_stray_further_from_adp_later_in_the_draft():
    adp, positions = np.arange(1., 41.), ["RB", "WR"] * 20
    early = _picks(5, adp, positions, {}).mean()
    late = _picks(120, adp, positions, {}).mean()
    assert late > 3 * early


@pytest.mark.parametrize("position", ["K", "DEF"])
def test_opponents_take_one_kicker_and_one_defense(position):
    slots = (*BOOMERS, "K", "DEF")
    picked = _picks(150, [1., 90.], [position, "WR"], {position: 1}, sims=500, slots=slots)
    assert set(picked) == {1}


def test_nobody_is_picked_when_nobody_is_left():
    shape = opponents.roster_shape(_league())
    picked = opponents.room_picks(np.array([1.]), np.array([0]), np.ones((2, 1), bool),
                                  np.zeros((2, len(shape.positions)), int), 5, shape,
                                  np.random.default_rng(0))
    assert list(picked) == [-1, -1]
