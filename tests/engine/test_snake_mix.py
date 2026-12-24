"""The "Room ADP mix" option, held to the research's own code where it has one."""
import ast
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ffdo.domain.models import DraftPick, DraftState, LeagueProfile, PlayerProfile, ValuedPlayer
from ffdo.engine import opponents, ros_value, snake_mix

SLOTS = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "BN", "BN", "BN", "BN", "BN")
OFFENSE = ("QB", "RB", "WR", "TE")
SCORING = {"pass_yd": 0.04, "pass_td": 4, "rush_yd": 0.1, "rush_td": 6, "rec": 0.5,
           "rec_yd": 0.1, "rec_td": 6}
RESEARCH = Path(__file__).parents[2] / "scripts/research"


def _league(slots=SLOTS, teams=12):
    return LeagueProfile(league_id="x", season=2026, num_teams=teams, roster_positions=slots,
                         scoring_settings=SCORING, budget=None)


def _player(pid, position, points):
    profile = PlayerProfile(player_id=pid, first_name="P", last_name=pid, position=position,
                            team="X", age=25, years_exp=3, injury_status=None, active=True)
    return ValuedPlayer(profile=profile, projected_points=points, adjusted_points=points,
                        vor=points - 100, tier=1, adjustments={})


def _pool(n=260, seed=0):
    """Players whose projection and ADP agree only roughly."""
    rng = np.random.default_rng(seed)
    points = np.sort(rng.uniform(20, 330, n))[::-1]
    order = np.argsort(np.arange(n) + rng.normal(0, 15, n))
    adp = {f"p{i}": float(rank + 1) for rank, i in enumerate(order)}
    share = rng.choice(OFFENSE, n, p=[.15, .3, .4, .15])
    return {f"p{i}": _player(f"p{i}", str(share[i]), points[i]) for i in range(n)}, adp


def _state(picks=(), order=None, teams=12, rounds=12):
    return DraftState(draft_id="d", draft_type="snake", status="drafting", num_teams=teams,
                      rounds=rounds, budget=None, picks=tuple(picks), draft_order=order)


def _pick(pick_no, player_id, roster_id, teams=12):
    return DraftPick(pick_no=pick_no, round=(pick_no - 1) // teams + 1, draft_slot=roster_id,
                     roster_id=roster_id, picked_by=None, player_id=player_id, amount=None)


def research(file, *names):
    path, scope = RESEARCH / file, {"np": np}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            node.decorator_list = []
            exec(compile(ast.Module([node], type_ignores=[]), str(path), "exec"), scope)
    return [scope[name] for name in names]


# -- values -----------------------------------------------------------------

def test_values_match_the_research():
    replacement, market_vor = research("snake.py", "replacement", "market_vor")
    valued, adp = _pool()
    league, ids = _league(), list(valued)
    pos = np.array([OFFENSE.index(valued[p].profile.position) for p in ids])
    cfg = SimpleNamespace(ded=(1, 2, 2, 1), flex=1, bench=5, teams=12, rounds=12)
    ours = .83 * np.array([valued[p].projected_points for p in ids])
    implied = ros_value.market_points(adp, {p: valued[p].profile for p in ids}, league)
    consensus = (ours + np.array([implied.get(p, 0.0) for p in ids])) / 2
    column = SimpleNamespace(to_numpy=lambda _type: np.array([adp[p] for p in ids]))
    want_ours = ours - replacement(ours, pos, cfg, "mid")[pos]
    want_room = market_vor({"df": {"adp": column}, "pos": pos}, cfg, ref=consensus)

    values = snake_mix.mixed_values(valued, adp, league)

    assert [values[p].ours for p in ids] == pytest.approx(want_ours)
    assert [values[p].room for p in ids] == pytest.approx(want_room)
    assert [values[p].mix for p in ids] == pytest.approx((want_ours + want_room) / 2)


def test_a_player_without_adp_is_worth_little_to_the_room():
    valued, adp = _pool()
    del adp["p0"]
    values = snake_mix.mixed_values(valued, adp, _league())
    assert values["p0"].room < min(values[p].room for p in adp if adp[p] < 250)


@pytest.mark.parametrize("adp", [{}, {"p1": 3.0, "p2": 9.0}])
def test_there_is_no_mix_without_enough_adp(adp):
    valued, _ = _pool()
    assert snake_mix.mixed_values(valued, adp, _league()) == {}
    assert snake_mix.build(valued, adp, _state(), _league(), 1) is None


# -- choosing a player ------------------------------------------------------

def test_choices_match_the_research():
    need_state, survival_weights, my_pick = research(
        "sim.py", "need_state", "survival_weights", "my_pick")
    rng = np.random.default_rng(3)
    shape = opponents.roster_shape(_league())
    column = np.array([shape.positions.index(p) for p in OFFENSE])
    for _ in range(60):
        n = 90
        adp, pos = np.sort(rng.uniform(1, 150, n)), rng.integers(0, 4, n)
        value, taken = 120 - adp + rng.normal(0, 25, n), rng.random(n) < 0.3
        counts, picks_left = rng.integers(0, 4, 4), int(rng.integers(1, 9))
        pick, gap = int(rng.integers(1, 100)), int(rng.integers(0, 22))
        want = my_pick(2, value, np.full(4, .15), .85, adp, pos, taken, counts,
                       np.array([1, 2, 2, 1]), 1, opponents.SPREAD_START,
                       opponents.SPREAD_PER_PICK, 0, pick - 1, pick + gap, .5,
                       np.array([2, 7, 7, 2]), picks_left)
        mine = np.zeros((1, 4), int)
        mine[0, column] = counts
        [got] = snake_mix.choose(value, adp, column[pos], taken[None], mine, shape,
                                 pick_no=pick, opponent_picks=gap, picks_left=picks_left)
        assert got == want


def _weights(counts, slots, picks_left):
    shape = opponents.roster_shape(_league(slots))
    row = np.array([[counts.get(p, 0) for p in shape.positions]])
    return dict(zip(shape.positions, snake_mix.position_weights(row, shape, picks_left)[0],
                    strict=True))


def test_the_last_picks_go_to_the_open_starting_spots():
    slots = ("QB", "RB", "WR", "TE", "K", "DEF", "BN", "BN")
    have = {"QB": 1, "RB": 2, "WR": 2, "TE": 1}
    assert _weights(have, slots, 2) == {"QB": 0, "RB": 0, "WR": 0, "TE": 0, "K": 1, "DEF": 1}


def test_a_second_kicker_is_never_worth_a_pick():
    slots = ("QB", "RB", "WR", "TE", "K", "BN", "BN")
    assert _weights({"K": 1}, slots, 6)["K"] == 0


def test_a_very_deep_roster_can_still_be_filled():
    full = {"QB": 2, "RB": 7, "WR": 7, "TE": 2}
    assert _weights(full, (*SLOTS, *["BN"] * 14), 8) == {
        "QB": .075, "RB": .075, "WR": .075, "TE": .075}


# -- the board's numbers ----------------------------------------------------

def _build(state, roster_id=1, league=None, pool=None, **kwargs):
    valued, adp = pool or _pool()
    return snake_mix.build(valued, adp, state, league or _league(), roster_id,
                           plan_sims=40, survival_sims=300, **kwargs)


def _by_adp(adp):
    return sorted(adp, key=adp.get)


def test_survival_looks_ahead_to_your_next_turn():
    _, adp = _pool()
    first, second, *_, last = _by_adp(adp)
    waiting = _build(_state(order={1: 3}))  # picks 1 and 2 come first
    assert 0 < waiting.survival[first] < 1
    assert waiting.survival[last] == 1

    picks = [_pick(1, first, 11), _pick(2, second, 12)]
    on_the_clock = _build(_state(picks, order={1: 3}))  # next turn at 22, after 18 others
    assert first not in on_the_clock.survival
    assert on_the_clock.survival[_by_adp(adp)[2]] < 0.1


def test_back_to_back_picks_cost_nothing_to_wait():
    _, adp = _pool()
    picks = [_pick(i + 1, pid, i + 1) for i, pid in enumerate(_by_adp(adp)[:11])]
    mix = _build(_state(picks, order={12: 12}), roster_id=12)  # picks 12 and 13
    assert {row["cost"] for row in mix.cost_of_waiting.values()} == {0}
    top = max(mix.values, key=lambda p: mix.values[p].mix if mix.scores.get(p) is not None else -999)
    assert mix.scores[top] == pytest.approx(mix.values[top].mix)


def test_score_takes_off_half_of_what_waiting_would_still_get_you():
    mix = _build(_state(order={1: 1}))
    valued, _ = _pool()
    for pid in list(valued)[:20]:
        position = valued[pid].profile.position
        expected = mix.cost_of_waiting[position]["expected_next"]
        assert mix.scores[pid] == pytest.approx(
            mix.values[pid].mix - 0.5 * max(0, expected), abs=0.01)


def test_drafted_players_and_filled_positions_have_no_score():
    slots = ("QB", "RB", "WR", "TE", "K", "BN")
    valued, adp = _pool()
    valued |= {"k1": _player("k1", "K", 150), "k2": _player("k2", "K", 140)}
    adp |= {"k1": 140., "k2": 150.}
    mix = _build(_state([_pick(1, "k1", 1)], order={1: 1}), league=_league(slots),
                 pool=(valued, adp))
    assert "k1" not in mix.scores
    assert mix.scores["k2"] is None
    assert mix.scores["p0"] is not None


def test_numbers_do_not_change_between_two_polls():
    state = _state([_pick(1, "p3", 1)])
    first, second = _build(state), _build(state)
    assert (first.scores, first.survival, first.plan) == (second.scores, second.survival, second.plan)


def test_board_works_before_the_seat_is_known():
    mix = _build(_state())
    _, adp = _pool()
    assert mix.plan is None  # as on the usual board
    assert mix.survival[_by_adp(adp)[0]] < 0.1  # one full round from now
    assert mix.scores["p0"] is not None


# -- the plan ---------------------------------------------------------------

def test_plan_covers_every_remaining_turn_and_fills_the_lineup():
    slots = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "BN", "BN")
    valued, adp = _pool()
    for i in range(20):
        valued[f"k{i}"], adp[f"k{i}"] = _player(f"k{i}", "K", 150 - i), 130.0 + i
    mix = _build(_state([_pick(1, _by_adp(adp)[0], 1)]), league=_league(slots), pool=(valued, adp))
    assert [p["pick_no"] for p in mix.plan["picks"]] == [24, 25, 48, 49, 72, 73, 96, 97, 120]
    assert mix.plan["picks"][-1]["most_likely_position"] == "K"  # not before it has to
    assert mix.plan["picks"][-1]["position_hit_rate"] > 0.8
    assert set(mix.plan) == {"picks", "expected_starting_vor", "sims_run"}
    assert set(mix.plan["picks"][0]) == {
        "pick_no", "picks_from_now", "most_likely_position", "position_hit_rate",
        "most_likely_player_id", "most_likely_player_name", "player_hit_rate"}


def test_expected_starting_vor_is_on_our_own_value():
    """So that it can be compared with the switch on and off."""
    league = _league(("RB", "BN"))
    valued, adp = _pool()
    valued = {pid: vp for pid, vp in valued.items() if vp.profile.position == "RB"}
    best = max(valued, key=lambda p: valued[p].vor)
    mix = _build(_state([_pick(1, best, 1)], rounds=2), league=league, pool=(valued, adp))
    assert mix.plan["expected_starting_vor"] == pytest.approx(valued[best].vor, abs=0.1)


def test_nothing_is_left_to_plan_once_your_roster_is_full():
    league = _league(("QB", "RB", "RB", "WR", "WR", "TE", "FLEX"), teams=2)
    valued, adp = _pool()
    mine = [1, 4, 5, 8, 9, 12, 13]
    picks = [_pick(n, f"p{n}", 1 if n in mine else 2, teams=2) for n in range(1, 14)]
    mix = _build(_state(picks, teams=2, rounds=7), league=league, pool=(valued, adp))
    assert mix.plan["picks"] == []
    assert set(mix.scores.values()) == {None}


def test_picks_the_app_could_not_identify_do_not_break_the_board():
    """ESPN players without a Sleeper match are missing from the picks."""
    _, adp = _pool()
    names = _by_adp(adp)
    picks = [_pick(n, names[n], opponents_seat(n))
             for n in range(1, 31) if n not in (2, 23, 26)]  # all three of team 2's
    mix = _build(_state(picks, order={2: 2}), roster_id=2)
    assert [p["pick_no"] for p in mix.plan["picks"]] == [47, 50, 71, 74, 95, 98, 119, 122, 143]
    assert mix.scores["p200"] is not None


def test_the_last_pick_of_all():
    _, adp = _pool()
    names = _by_adp(adp)
    picks = [_pick(n, names[n], opponents_seat(n)) for n in range(1, 144)]
    mix = _build(_state(picks, order={1: 1}))
    assert [p["pick_no"] for p in mix.plan["picks"]] == [144]
    assert any(score is not None for score in mix.scores.values())


def opponents_seat(pick_no, teams=12):
    turn, seat = divmod(pick_no - 1, teams)
    return seat + 1 if turn % 2 == 0 else teams - seat
