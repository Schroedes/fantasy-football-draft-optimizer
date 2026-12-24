import ast
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ffdo.domain.models import (
    GamesSoFar, LeagueProfile, PlayerProfile, SeasonProjection, SeasonStatLine,
    WeeklyProjection,
)
from ffdo.engine import dynasty_value, ros_value


def _league():
    return LeagueProfile(league_id="x", season=2026, num_teams=12,
                         roster_positions=("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "BN", "BN"),
                         scoring_settings={"pass_yd": 0.04, "pass_td": 4.0,
                                           "rush_yd": 0.1, "rush_td": 6.0,
                                           "rec": 1.0, "rec_yd": 0.1, "rec_td": 6.0},
                         budget=200)


def _profile(pid, pos, *, age=26, exp=4, active=True, injury=None):
    return PlayerProfile(player_id=pid, first_name=pos, last_name=pid, position=pos,
                         team="X", age=age, years_exp=exp, injury_status=injury, active=active)


def _proj(pid, stats):
    return SeasonProjection(player_id=pid, season=2026, stats=stats, last_modified=None)


# A full-season RB projection worth ~200 pts under _league()'s scoring:
_RB_STATS = {"rush_yd": 1200.0, "rush_td": 10.0, "rec": 40.0, "rec_yd": 300.0}


def test_early_season_stays_near_preseason():
    profiles = {"rb": _profile("rb", "RB")}
    proj = {"rb": _proj("rb", _RB_STATS)}
    # week 2, banked 24 pts (a ~12/game pace, well under the ~200/18 ≈ 11.1... actually on pace)
    v_wk2 = ros_value.roster_value(
        ["rb"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={"rb": 24.0}, weeks_played=2)
    v_pre = ros_value.roster_value(
        ["rb"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={}, weeks_played=0)
    # Per week left, week 2's value is still close to preseason: 13.8 against
    # 14.7, though he scored only 12 a game.
    assert abs(v_wk2["rb"].projected_points / 16 - v_pre["rb"].projected_points / 18) < 1.0


def test_underperformer_vor_drops_by_midseason():
    profiles = {"rb": _profile("rb", "RB"), "rb2": _profile("rb2", "RB")}
    proj = {"rb": _proj("rb", _RB_STATS), "rb2": _proj("rb2", _RB_STATS)}
    # rb2 is on pace; rb is way under (5 pts/game through 10 weeks = 50 banked)
    valued = ros_value.roster_value(
        ["rb", "rb2"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={"rb": 50.0, "rb2": 110.0}, weeks_played=10)
    assert valued["rb"].vor < valued["rb2"].vor


def test_redraft_subtracts_banked_dynasty_does_not():
    profiles = {"rb": _profile("rb", "RB", age=24)}
    proj = {"rb": _proj("rb", _RB_STATS)}
    kw = dict(season_proj=proj, profiles=profiles, actuals={"rb": 120.0}, weeks_played=10)
    redraft = ros_value.roster_value(["rb"], _league(), resolved_format="redraft", **kw)
    dynasty = ros_value.roster_value(["rb"], _league(), resolved_format="dynasty", **kw)
    # dynasty keeps ~full-season value (x age curve); redraft is what's LEFT
    assert dynasty["rb"].projected_points > redraft["rb"].projected_points


def test_injured_out_player_is_zeroed():
    profiles = {"rb": _profile("rb", "RB", injury="IR")}
    proj = {"rb": _proj("rb", _RB_STATS)}
    valued = ros_value.roster_value(
        ["rb"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={}, weeks_played=5)
    assert valued["rb"].projected_points == 0.0


def test_player_without_a_projection_is_omitted():
    profiles = {"rb": _profile("rb", "RB")}
    valued = ros_value.roster_value(
        ["rb", "ghost"], _league(), resolved_format="redraft", season_proj={"rb": _proj("rb", _RB_STATS)},
        profiles=profiles, actuals={}, weeks_played=0)
    assert "ghost" not in valued


def _two_backs(goal="years", **kw):
    """A young back and an old one projected for the same points, and enough
    worse ones to make a league."""
    profiles = {"young": _profile("young", "RB", age=22), "old": _profile("old", "RB", age=31),
                **{f"rb{n}": _profile(f"rb{n}", "RB") for n in range(40)}}
    proj = {pid: _proj(pid, _RB_STATS if pid in ("young", "old") else {"rush_yd": 1500.0 - 20 * n})
            for n, pid in enumerate(profiles)}
    return ros_value.roster_value(
        list(profiles), _league(), resolved_format="dynasty", season_proj=proj,
        profiles=profiles, actuals={}, goal=goal, **{"weeks_played": 0, **kw})


def test_youth_counts_in_dynasty():
    valued = _two_backs()
    assert valued["young"].vor > 1.3 * valued["old"].vor > 0.0
    assert valued["young"].projected_points == valued["old"].projected_points


def test_win_now_ignores_youth_before_the_season():
    valued = _two_backs("now")
    assert valued["young"].vor == pytest.approx(valued["old"].vor)


def test_kickers_are_valued_on_this_season_alone_in_dynasty():
    league = replace(_league(), roster_positions=(*_league().roster_positions, "K"))
    profiles = {f"k{n}": _profile(f"k{n}", "K", age=25 + n) for n in range(15)}
    valued = ros_value.roster_value(
        list(profiles), league, resolved_format="dynasty",
        season_proj={pid: _proj(pid, {"rush_yd": 1000.0 - 10 * n}) for n, pid in enumerate(profiles)},
        profiles=profiles, actuals={}, weeks_played=0)
    assert valued["k0"].vor == pytest.approx(12.0)      # 100 points against the thirteenth's 88
    assert valued["k14"].vor == pytest.approx(-2.0)


def test_redraft_branch_ignores_history_entirely():
    profiles = {"rb": _profile("rb", "RB", age=24)}
    proj = {"rb": _proj("rb", _RB_STATS)}
    kw = dict(season_proj=proj, profiles=profiles, actuals={"rb": 50.0}, weeks_played=5)
    without = ros_value.roster_value(["rb"], _league(), resolved_format="redraft", **kw)
    with_extra = ros_value.roster_value(
        ["rb"], _league(), resolved_format="redraft",
        history={"rb": []}, **kw)
    assert without["rb"].projected_points == with_extra["rb"].projected_points


def test_durability_adjustment_applies_when_promoted_and_history_shows_missed_games():
    """Only meaningful once DURABILITY_WEIGHT is nonzero -- this test (and
    the code it exercises) only exist in the committed diff if Task 8
    actually promoted it (Step 4b's branch); if Task 8 took Step 4a, this
    test is not added at all.

    The exact promoted weight's magnitude isn't knowable at plan-writing
    time, so this asserts a DIRECTION (a fragile player scores lower once
    durability is live), not an exact value -- this is a real, complete,
    runnable test, not a placeholder; only the underlying DURABILITY_WEIGHT
    constant it depends on is determined by an earlier step.

    Deviation from the brief's literal single-player verbatim text (see
    Task 8's ledger ruling addendum): a bystander "rb2" is included in both
    calls. With only "rb" in the pool, engine.replacement.replacement_levels
    sets RB replacement level to "rb"'s own (pre-adjustment) value -- a
    self-referential gap of exactly zero -- which zeroes out both the
    durability cost itself (build's gap-to-replacement uses that same
    degenerate replacement_ppg) and the final VOR, regardless of
    DURABILITY_WEIGHT's magnitude. This is a pool-size artifact of
    unmodified Task 6 code, not a defect in the durability wiring. "rb2"
    carries a fixed, unrelated stat line and no history entry in either
    call, so it does not itself change between the two calls -- it only
    exists to give the position a real (non-degenerate) replacement level.
    """
    profiles = {"rb": _profile("rb", "RB", age=26), "rb2": _profile("rb2", "RB", age=26)}
    proj = {"rb": _proj("rb", _RB_STATS),
            "rb2": _proj("rb2", {"rush_yd": 600.0, "rush_td": 4.0,
                                  "rec": 20.0, "rec_yd": 150.0})}
    fragile_history = {"rb": [
        SeasonStatLine(player_id="rb", season=2023, games_played=8,
                       season_length=17, stats={}),
        SeasonStatLine(player_id="rb", season=2024, games_played=9,
                       season_length=18, stats={}),
        SeasonStatLine(player_id="rb", season=2025, games_played=10,
                       season_length=18, stats={}),
    ]}
    with_history = ros_value.roster_value(
        ["rb", "rb2"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={}, weeks_played=0, history=fragile_history)
    without_history = ros_value.roster_value(
        ["rb", "rb2"], _league(), resolved_format="redraft", season_proj=proj,
        profiles=profiles, actuals={}, weeks_played=0)
    assert with_history["rb"].vor < without_history["rb"].vor


def _research_function(file, name):
    """A function out of the research scripts, whose own dependencies (numba,
    pandas, the data archive) the app's environment doesn't have."""
    path = Path(__file__).resolve().parents[2] / "scripts" / "research" / file
    [node] = [n for n in ast.parse(path.read_text(encoding="utf-8")).body
              if isinstance(n, ast.FunctionDef) and n.name == name]
    node.decorator_list = []
    scope = {"np": np, "K": 4, "W": 17}
    exec(compile(ast.Module([node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class _Column:
    def __init__(self, values): self._values = values
    def to_numpy(self): return self._values


class _Board:
    def __init__(self, proj): self.proj = _Column(proj)


def test_levels_equal_the_research_half_and_half_every_week():
    """Roadmap package E's "done when", against the research code itself."""
    rng = np.random.default_rng(0)
    players = 200
    proj = rng.uniform(0, 350, players)
    market = rng.uniform(0, 300, players)
    scored = rng.uniform(0, 30, (players, 17)) * (rng.random((players, 17)) > 0.2)
    # Zeros in runs of every length, for byes and injuries.
    weekly = rng.uniform(1, 25, (players, 17)) * (rng.random((players, 17)) > rng.random((players, 1)))

    app = _research_function("ros_eval.py", "app_level")({"df": _Board(proj), "act": scored})
    prj = _research_function("sim.py", "ros_level")(weekly, market / 17)

    for i in range(players):
        for played in range(17):
            pace = ros_value.pace_level(proj[i] / 17, scored[i, :played].sum(), played)
            projected = ros_value.projection_level(market[i] / 17, weekly[i, :played + 1])
            assert (pace + projected) / 2 == pytest.approx((app[i, played] + prj[i, played]) / 2)


def _week(**points):
    """Projections worth `points` under _league()'s scoring."""
    return {pid: WeeklyProjection(player_id=pid, season=2026, week=1, stats={"rush_yd": pts * 10})
            for pid, pts in points.items()}


def _rb_points(*, weekly, adp=None, fmt="redraft", position="RB", **kw):
    args = {"season_proj": {"p": _proj("p", {"rush_yd": 1700.0})},    # 10 a game
            "profiles": {"p": _profile("p", position)},
            "actuals": {"p": 40.0}, "weeks_played": 4, **kw}
    league = replace(_league(), roster_positions=("QB", "RB", "WR", "TE", "K"))
    return ros_value.roster_value(
        ["p"], league, resolved_format=fmt, weekly=weekly, adp=adp, **args)["p"].projected_points


def test_value_is_the_average_of_both_estimates_times_the_weeks_left():
    # Pace: 10 preseason and 10 a week so far. Projections: 10 preseason and
    # 20 a week, half and half after four weeks, so 15.
    assert _rb_points(weekly=[_week(p=20.0)] * 5) == pytest.approx((10 + 15) / 2 * 14)


@pytest.mark.parametrize("weekly", [None, [], [_week(p=20.0)] * 4 + [None]])
def test_without_the_coming_weeks_projections_value_rests_on_pace(weekly):
    assert _rb_points(weekly=weekly) == pytest.approx(10 * 14)


def test_a_past_week_nobody_could_fetch_is_not_an_absence():
    known = _rb_points(weekly=[_week(p=20.0)] * 5)
    assert _rb_points(weekly=[_week(p=20.0), None, None, _week(p=20.0), _week(p=20.0)]) == known
    assert _rb_points(weekly=[_week(p=20.0), {}, {}, {}, {}]) < known


@pytest.mark.parametrize("kw", [{"fmt": "dynasty"}, {"position": "K"}])
def test_dynasty_and_kickers_ignore_weekly_projections(kw):
    assert (_rb_points(weekly=[_week(p=20.0)] * 5, adp={"p": 1.0}, **kw)
            == _rb_points(weekly=None, **kw))


def test_players_still_rank_once_the_season_is_over():
    done = {"weeks_played": 18, "weekly": [_week(p=20.0)] * 18}
    assert _rb_points(actuals={"p": 300.0}, **done) > _rb_points(actuals={"p": 100.0}, **done) > 0


def test_market_points_fall_with_adp_rank_and_stop_at_the_undrafted():
    profiles = {f"rb{i}": _profile(f"rb{i}", "RB") for i in range(60)}
    profiles |= {"k": _profile("k", "K"), "late": _profile("late", "RB")}
    adp = {f"rb{i}": float(1 + 3 * i) for i in range(60)} | {"k": 5.0, "late": 400.0}

    points = ros_value.market_points(adp, profiles, _league())

    ordered = [points[f"rb{i}"] for i in range(60)]
    assert ordered == sorted(ordered, reverse=True) and ordered[0] > 250 and ordered[-1] >= 0
    assert "k" not in points and "late" not in points


def test_adp_replaces_the_preseason_projection_in_the_second_estimate():
    weekly = [_week(p=20.0)] * 5
    # Drafted first at his position, which has meant about 20 points a game.
    assert _rb_points(weekly=weekly, adp={"p": 1.0}) > _rb_points(weekly=weekly)
    # Other players have an ADP and he doesn't: nobody drafted him.
    undrafted = _rb_points(weekly=weekly, adp={"other": 1.0})
    assert undrafted == pytest.approx((10 + 10) / 2 * 14)


# ---- injuries and missed games in dynasty ----

def _dynasty_player(*, position="RB", injury=None, team="X", banked=75.0, weeks=15,
                    games=None, active=True, projection=_RB_STATS, last_season=None):
    """One player projected for about 290 points who has scored `banked`.
    `games` is (played, missed) or (played, missed, ruled out), and
    `last_season` (games, rushing yards)."""
    profile = replace(_profile("p", position, injury=injury, active=active), team=team)
    return ros_value.roster_value(
        ["p"], _league(), resolved_format="dynasty", season_proj={"p": _proj("p", projection)},
        profiles={"p": profile}, actuals={"p": banked}, weeks_played=weeks,
        history=None if last_season is None else {"p": [SeasonStatLine(
            "p", _league().season - 1, last_season[0], 18, {"rush_yd": last_season[1]})]},
        games=None if games is None else {"p": GamesSoFar(*games)})["p"]


def _dynasty_points(**kw):
    return _dynasty_player(**kw).projected_points


def test_an_injured_dynasty_player_keeps_his_future_seasons():
    healthy = _dynasty_player(games=(5, 0), weeks=5).vor
    hurt = _dynasty_player(injury="IR", games=(5, 0), weeks=5).vor
    # He loses the rest of this season, one of the six that count.
    assert 0.6 * healthy < hurt < 0.9 * healthy


@pytest.mark.parametrize("status", ["Out", "PUP", "Sus"])
def test_a_shorter_absence_costs_a_dynasty_player_nothing(status):
    assert _dynasty_player(injury=status, games=(5, 0), weeks=5).vor == _dynasty_player(
        games=(5, 0), weeks=5).vor


def test_injured_reserve_costs_less_the_less_of_the_season_is_left():
    def share(weeks):
        kw = dict(weeks=weeks, banked=15.0 * weeks, games=(weeks, 0))
        return _dynasty_player(injury="IR", **kw).vor / _dynasty_player(**kw).vor
    assert share(2) < share(10) < share(18) == 1.0


def test_an_inactive_dynasty_player_is_still_worth_nothing():
    assert _dynasty_player(active=False).vor == 0.0


def test_games_missed_do_not_lower_a_dynasty_players_level():
    # 15 points a game in both, though one of them missed ten games.
    missed_ten = _dynasty_points(banked=75.0, games=(5, 10))
    assert missed_ten > _dynasty_points(banked=75.0)
    # Five games are weaker evidence than fifteen, so he sits nearer his projection.
    five_weeks = _dynasty_points(banked=75.0, weeks=5)
    assert missed_ten == pytest.approx(five_weeks)


def test_a_player_who_missed_nothing_is_valued_as_before():
    assert _dynasty_points(banked=200.0, games=(15, 0)) == _dynasty_points(banked=200.0)


@pytest.mark.parametrize("kw", [
    {"position": "QB", "games": (3, 12)},          # on the bench for all twelve
    {"games": (0, 15), "banked": 0.0},             # never played
    {"games": (3, 12), "team": None},              # cut
])
def test_games_missed_count_against_a_healthy_player_who_may_have_lost_his_job(kw):
    assert _dynasty_points(**kw) == _dynasty_points(**{**kw, "games": None})


@pytest.mark.parametrize("position, games", [("QB", (3, 12)), ("RB", (0, 15))])
def test_games_missed_do_not_count_against_anyone_hurt_now(position, games):
    kw = dict(position=position, injury="IR", banked=15.0 * games[0])
    assert _dynasty_points(games=games, **kw) > _dynasty_points(games=None, **kw)


def test_only_the_games_a_healthy_quarterback_was_ruled_out_of_are_left_out():
    def value(*games):
        return _dynasty_points(position="QB", banked=36.0, games=games)
    assert value(12, 3, 3) > value(12, 3, 1) > value(12, 3, 0)
    # Ruled out of all three counts the same as playing every one of twelve.
    assert value(12, 3, 3) == pytest.approx(
        _dynasty_points(position="QB", banked=36.0, weeks=12, games=(12, 0)))


def test_an_injured_player_nobody_projected_is_valued_on_his_last_season():
    def value(last_season, **kw):
        return _dynasty_points(**{"injury": "IR", "banked": 0.0, "games": (0, 15), "projection": {},
                                  "last_season": last_season, **kw})
    assert value((16, 1600.0)) > value((16, 800.0)) > 0.0
    assert value((8, 800.0)) > value((16, 800.0))       # points a game, not a total
    assert value((16, 1600.0), weeks=0, games=None) > 0.0     # before the season too
    assert value((3, 300.0)) == 0.0                     # too few games to go on
    assert value(None) == 0.0
    assert value((16, 1600.0), injury=None) == 0.0      # healthy, and still nobody wants him
    # A real projection always wins.
    projected = dict(projection=_RB_STATS, games=(0, 15))
    same_games = value((16, 1600.0), **projected), value((16, 800.0), **projected)
    assert same_games[0] == same_games[1]


def test_he_keeps_that_value_once_he_is_back():
    def value(**kw):
        return _dynasty_points(banked=10.0, weeks=15, projection={}, last_season=(16, 1600.0), **kw)
    assert value(games=(1, 14)) > value(games=None)


def test_redraft_ignores_games_missed():
    def value(games):
        return ros_value.roster_value(
            ["p"], _league(), resolved_format="redraft", season_proj={"p": _proj("p", _RB_STATS)},
            profiles={"p": _profile("p", "RB")}, actuals={"p": 75.0}, weeks_played=10, games=games)
    assert value({"p": GamesSoFar(5, 5, 5)}) == value(None)


def test_the_models_forecast_replaces_the_ageing_table_for_later_seasons():
    seen = {}

    def forecast(starters, players, history):
        seen.update(starters=starters, players=players)
        return {"p": [ahead] * 5}

    def worth(**kw):
        return ros_value.roster_value(
            ["p"], _league(), resolved_format="dynasty",
            season_proj={"p": _proj("p", {"rush_yd": 1000.0})},
            profiles={"p": _profile("p", "RB")}, actuals={"p": 100.0}, weeks_played=18, **kw)["p"].vor

    ahead = 0.0
    this_season_only = worth(later_seasons=forecast)
    ahead = 100.0
    seasons = 5 + dynasty_value.LEAST_THIS_SEASON
    assert worth(later_seasons=forecast) - this_season_only == pytest.approx(
        500.0 / seasons * dynasty_value.SCALE["years"])
    assert seen["starters"] == {"RB": 1}
    assert seen["players"]["p"] == (1.0, ros_value.USUAL_SHARE)
    # Nobody the model can place: back to the table.
    assert worth(later_seasons=lambda *_: {}) == worth()


@pytest.mark.parametrize("points, games, left, share", [
    (50.0, None, 1.0, 0.9), (50.0, GamesSoFar(5, 5), 0.0, 0.5),
    (50.0, GamesSoFar(5, 5), 0.5, 0.7), (0.0, None, 1.0, 0.0)])
def test_share_of_games_played_moves_from_the_usual_to_what_happened(points, games, left, share):
    assert ros_value._share_played(points, games, left) == pytest.approx(share)
