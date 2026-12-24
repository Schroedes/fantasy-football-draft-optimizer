import numpy as np
import pytest

from ffdo.domain.models import LeagueProfile, PlayerProfile, RosterEntry
from ffdo.engine import chopped
from ffdo.engine.chopped import TeamOutlook, cut_risks, hoards_faab, whole_percents


def _team(rid, expected, spread, points_for=0.0):
    return TeamOutlook(rid, expected, spread, points_for)


# ---- cut_risks ----

@pytest.mark.parametrize("teams", [
    [_team(i, 100 + 3 * i, 20 + i) for i in range(12)],
    [_team(1, 60.0, 0.0), _team(2, 90.0, 4.0), _team(3, 110.0, 25.0), _team(4, 75.0, 0.0)],
    [_team(1, 200.0, 0.0), _team(2, 90.0, 5.0)],
    [_team(1, 10.0, 0.0), _team(2, 150.0, 5.0)],
    [_team(1, 100.0, 1.0), _team(2, 100.0, 30.0)],
    [_team(1, 80.0, 0.0), _team(2, 81.0, 0.0)],
    [_team(1, 80.0, 10.0)],
])
def test_risks_add_up_to_one(teams):
    risks = cut_risks(teams)
    assert set(risks) == {t.roster_id for t in teams}
    assert sum(risks.values()) == pytest.approx(1.0)
    assert all(0 <= r <= 1 for r in risks.values())


def test_equal_teams_share_the_risk_equally():
    risks = cut_risks([_team(i, 110.0, 22.0) for i in range(8)])
    assert list(risks.values()) == pytest.approx([1 / 8] * 8)


def test_two_teams_match_the_textbook_answer():
    # P(X < Y) for normals: Phi((my - mx) / sqrt(sx^2 + sy^2)) = Phi(10 / 25)
    risks = cut_risks([_team(1, 100.0, 15.0), _team(2, 110.0, 20.0)])
    assert risks[1] == pytest.approx(0.65542, abs=1e-4)


def test_matches_a_simulation_with_finished_and_unfinished_teams():
    teams = [_team(1, 95.0, 0.0), _team(2, 105.0, 12.0), _team(3, 120.0, 25.0), _team(4, 99.0, 0.0)]
    rng = np.random.default_rng(1)
    scores = np.array([t.expected + t.spread * rng.normal(size=400_000) for t in teams])
    simulated = np.bincount(scores.argmin(0), minlength=4) / 400_000
    risks = cut_risks(teams)
    assert [risks[t.roster_id] for t in teams] == pytest.approx(list(simulated), abs=0.004)
    assert risks[4] == 0.0   # already beat a finished team


def test_when_everyone_is_done_the_lowest_is_cut_and_season_points_break_a_tie():
    teams = [_team(1, 88.0, 0.0, 900.0), _team(2, 88.0, 0.0, 850.0), _team(3, 90.0, 0.0, 700.0)]
    assert cut_risks(teams) == {1: 0.0, 2: 1.0, 3: 0.0}


def test_no_teams():
    assert cut_risks([]) == {}
    assert whole_percents({}) == {}


def test_whole_percents_add_up_to_100():
    assert sum(whole_percents({i: 1 / 7 for i in range(7)}).values()) == 100
    assert whole_percents({1: 0.5, 2: 0.496, 3: 0.004}) == {1: 50, 2: 50, 3: 0}
    assert whole_percents({1: 1.0, 2: 0.0}) == {1: 100, 2: 0}


# ---- team_outlook ----

_LEAGUE = LeagueProfile(
    league_id="L", season=2026, num_teams=2,
    roster_positions=("QB", "RB", "WR", "FLEX", "BN", "BN", "IR"),
    scoring_settings={}, budget=None)
_POS = {"qb": "QB", "rb1": "RB", "rb2": "RB", "wr1": "WR", "wr2": "WR"}
_PROJ = {"qb": 20.0, "rb1": 15.0, "rb2": 9.0, "wr1": 12.0, "wr2": 10.0}


def _profiles(**injured):
    return {pid: PlayerProfile(pid, pid, "", pos, pid.upper(), 25, 3, injured.get(pid), True)
            for pid, pos in _POS.items()}


def _outlook(starters=("qb", "rb1", "wr1", "rb2"), *, profiles=None, live=None,
             started=(), finished=(), bye=(), reserve=(), league=_LEAGUE):
    roster = RosterEntry(1, "T", tuple(_POS), tuple(starters), 0, 0, 0, 500.0, 0.0,
                         reserve_ids=tuple(reserve))
    return chopped.team_outlook(
        roster, league, projected=_PROJ, live_points=live or {},
        profiles=profiles or _profiles(), started_teams=frozenset(started),
        finished_teams=frozenset(finished), bye_teams=frozenset(bye))


def test_expects_the_best_lineup_not_the_one_set():
    out = _outlook()                                 # wr2 (10) beats rb2 (9) in FLEX
    assert out.expected == pytest.approx(57.0)
    assert out.spread > 0
    assert out.points_for == 500.0


@pytest.mark.parametrize("kwargs", [
    {"bye": ("WR2",)}, {"reserve": ("wr2",)}, {"profiles": _profiles(wr2="Out")}])
def test_players_who_cannot_play_are_left_out(kwargs):
    assert _outlook(**kwargs).expected == pytest.approx(56.0)


def test_a_started_bench_player_cannot_be_used():
    out = _outlook(started=("WR2",), finished=("WR2",), live={"wr2": 40.0})
    assert out.expected == pytest.approx(56.0)


def test_a_finished_starter_counts_what_he_scored():
    before = _outlook()
    out = _outlook(started=("RB2",), finished=("RB2",), live={"rb2": 3.0})
    assert out.expected == pytest.approx(20 + 15 + 12 + 3)   # keeps FLEX, wr2 can't replace him
    assert out.spread < before.spread


def test_a_starter_mid_game_counts_the_higher_of_points_and_projection():
    assert _outlook(started=("QB",), live={"qb": 2.0}).expected == pytest.approx(57.0)
    assert _outlook(started=("QB",), live={"qb": 31.0}).expected == pytest.approx(68.0)


def test_nothing_is_uncertain_once_every_starter_is_done():
    teams = tuple(p.upper() for p in _POS)
    out = _outlook(started=teams, finished=teams,
                   live={"qb": 11.0, "rb1": 0.0, "wr1": 5.5, "rb2": 1.0, "wr2": 30.0})
    assert (out.expected, out.spread) == (17.5, 0.0)


def test_a_cut_team_has_no_players():
    alive = RosterEntry(1, "A", ("p",), (), 0, 0, 0, 0.0, 0.0)
    cut = RosterEntry(2, "B", (), (), 0, 0, 0, 0.0, 0.0)
    assert chopped.survivors([alive, cut]) == [alive]


# ---- hoards_faab ----

def test_the_third_that_spent_least_is_hoarding():
    spent = {1: 71.0, 2: 300.0, 3: 90.0, 4: 250.0, 5: 400.0, 6: 500.0}
    assert [r for r in spent if hoards_faab(spent, r, 5)] == [1, 3]


def test_no_warning_early_level_with_few_teams_or_when_cut():
    spent = {1: 0.0, 2: 300.0, 3: 200.0, 4: 250.0}
    assert hoards_faab(spent, 1, 4)
    assert not hoards_faab(spent, 1, 3)
    assert not hoards_faab(dict.fromkeys(range(8), 0.0), 1, 6)
    assert not hoards_faab({1: 0.0, 2: 5.0, 3: 9.0}, 1, 6)
    assert not hoards_faab(spent, 9, 6)
