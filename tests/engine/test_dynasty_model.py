import dataclasses
from datetime import date

import numpy as np
import pytest

from ffdo.domain.models import DraftedPlayer, PlayerProfile, SeasonStatLine
from ffdo.engine.dynasty_model import DynastyModel
from ffdo.ingest import nfl_history

SCORING = {"pass_yd": 0.04, "pass_td": 4, "pass_int": -1, "rush_yd": 0.1, "rush_td": 6,
           "rec": 0.5, "rec_yd": 0.1, "rec_td": 6, "fum_lost": -2}
STARTERS = {"QB": 26, "RB": 38, "WR": 54, "TE": 16}


@pytest.fixture(scope="module")
def model():
    return DynastyModel(nfl_history.seasons(), SCORING, STARTERS)


def _forecast(model, *, position="WR", age=24, pick=20, points=1.3, share=0.9, years=2,
              born=None, lines=(), season=2026, pid="new"):
    profile = PlayerProfile(pid, "A", "B", position, "X", age, years, None, True)
    drafted = {} if pick is None else {pid: DraftedPlayer(pick, born)}
    return model.outlook({pid: (points, share)}, {pid: profile}, drafted, {pid: lines},
                         season).get(pid)


def test_the_history_has_every_season_and_the_players_who_never_came_back():
    h = nfl_history.seasons()
    assert set(range(1999, 2026)) <= set(h.season.tolist())
    keys = list(zip(h.player.tolist(), h.season.tolist(), strict=True))
    assert len(keys) == len(set(keys))
    # Without empty seasons for players who were finished, everybody would last.
    assert (h.games == 0).mean() > 0.2
    assert nfl_history.players()["6804"] == DraftedPlayer(26, date(1998, 11, 2))  # Jordan Love


def test_five_seasons_none_below_zero(model):
    forecast = _forecast(model)
    assert len(forecast) == 5 and min(forecast) >= 0.0


@pytest.mark.parametrize("position", STARTERS)
def test_an_older_player_has_less_ahead_than_a_young_one_as_good(model, position):
    young, old = (_forecast(model, position=position, age=age, points=1.5) for age in (24, 34))
    assert young[4] > 1.5 * old[4]


def test_an_early_pick_who_sits_keeps_more_value_than_a_late_one(model):
    first, late = (_forecast(model, position="QB", years=0, points=0.0, share=0.0, pick=pick)
                   for pick in (13, 220))
    assert sum(first) > 2 * sum(late)


def test_it_learns_under_the_leagues_own_scoring():
    history = nfl_history.seasons()
    catches = DynastyModel(history, {"rec": 1.0}, STARTERS)
    yards = DynastyModel(history, {"rec_yd": 0.1}, STARTERS)
    who = np.flatnonzero((history.season == 2025) & (history.position == "RB"))
    assert not np.allclose(catches.predict("RB", catches.inputs.take(who)),
                           yards.predict("RB", yards.inputs.take(who)))


def test_a_bonus_for_tight_end_catches_only_counts_for_tight_ends():
    history = nfl_history.seasons()
    plain, bonus = (DynastyModel(history, {**SCORING, **extra}, STARTERS)
                    for extra in ({}, {"bonus_rec_te": 1.0}))
    ends = history.position == "TE"
    np.testing.assert_allclose(bonus._above[~ends], plain._above[~ends])
    assert bonus._above[ends].sum() > plain._above[ends].sum()


def test_a_test_on_the_past_never_sees_what_came_after():
    history = nfl_history.seasons()
    later = history.season > 2015
    changed = dataclasses.replace(
        history, stats={k: np.where(later, 7 * v + 3, v) for k, v in history.stats.items()},
        games=np.where(later, 5, history.games))
    who = np.flatnonzero((history.season == 2015) & (history.position == "WR"))
    a, b = (DynastyModel(h, SCORING, STARTERS, known_through=2015) for h in (history, changed))
    np.testing.assert_allclose(a.predict("WR", a.inputs.take(who)),
                               b.predict("WR", b.inputs.take(who)))


def test_someone_gone_for_three_seasons_is_worth_nothing(model):
    assert _forecast(model, position="QB", age=45, years=23, points=0.0, share=0.0) == [0.0] * 5
    # A rookie who hasn't played yet isn't gone.
    assert sum(_forecast(model, position="QB", years=0, points=0.0, share=0.0)) > 0


def test_a_season_missing_from_the_history_comes_from_sleepers_stats(model):
    good = SeasonStatLine("new", 2026, 17, 18, {"rec": 100.0, "rec_yd": 1500.0, "rec_td": 10.0})
    assert _forecast(model, season=2027, lines=[good]) > _forecast(model, season=2027)


def test_age_comes_from_the_birth_date_when_it_is_known(model):
    assert _forecast(model, age=40, born=date(2002, 7, 1)) == pytest.approx(
        _forecast(model, age=24, born=date(2002, 7, 1)))


@pytest.mark.parametrize("kw", [{"position": "K"}, {"age": None, "pick": None}])
def test_leaves_out_whom_it_cannot_place(model, kw):
    assert _forecast(model, **kw) is None
