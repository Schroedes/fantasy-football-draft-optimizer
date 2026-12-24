import pytest

from ffdo.domain.constants import DYNASTY_POINTS_KEPT
from ffdo.domain.models import PlayerProfile
from ffdo.engine import dynasty_value


def _profile(age=26, pos="RB"):
    return PlayerProfile(player_id="p", first_name="A", last_name="B", position=pos, team="X",
                         age=age, years_exp=4, injury_status=None, active=True)


def _worth(points, age, pos="RB", *, season_left=1.0, **kw):
    outlook = dynasty_value.season_outlook(points, _profile(age, pos))
    return dynasty_value.value(outlook, 150.0, season_left=season_left, **kw)


def test_the_outlook_covers_this_season_and_the_next_five():
    kept = DYNASTY_POINTS_KEPT["RB"]
    outlook = dynasty_value.season_outlook(200.0, _profile(26))
    assert len(outlook) == 6
    assert outlook[:3] == pytest.approx([200.0, 200.0 * kept[26], 200.0 * kept[26] * kept[27]])


def test_an_old_running_back_is_nearly_done_in_five_years():
    # Real ones kept about 0 to 10%. The curve this replaced said 80 to 100%.
    outlook = dynasty_value.season_outlook(200.0, _profile(32))
    assert outlook[5] < 0.1 * outlook[0]


@pytest.mark.parametrize("age, pos", [(None, "RB"), (26, "K")])
def test_without_an_age_or_a_known_position_nothing_changes(age, pos):
    assert dynasty_value.season_outlook(150.0, _profile(age, pos)) == [150.0] * 6


@pytest.mark.parametrize("age", [18, 50])
def test_ages_off_the_table_use_its_nearest_end(age):
    kept = DYNASTY_POINTS_KEPT["RB"]
    share = kept[min(kept)] if age == 18 else kept[max(kept)]
    assert dynasty_value.season_outlook(100.0, _profile(age))[1] == pytest.approx(100.0 * share)


def test_a_young_player_beats_an_older_one_who_scores_a_bit_more_today():
    assert _worth(200.0, 23) > _worth(230.0, 31)
    assert _worth(200.0, 23, goal="now") < _worth(230.0, 31, goal="now")


def test_this_season_counts_only_for_what_is_left_of_it():
    # He declines, so the more of the season is left, the more he is worth.
    values = [_worth(230.0, 31, season_left=left) for left in (1.0, 0.5, 0.0)]
    assert values == sorted(values, reverse=True) and len(set(values)) == 3


def test_missing_this_season_costs_nothing_once_it_is_over():
    def cost(left):
        kw = dict(season_left=left)
        return _worth(230.0, 25, **kw) - _worth(230.0, 25, out_for_season=True, **kw)
    assert cost(1.0) > cost(0.2) > cost(0.0) == 0.0


def test_win_now_looks_one_season_ahead_whenever_it_starts():
    outlook = [200.0, 180.0, 900.0, 900.0, 900.0, 900.0]   # what comes later doesn't matter
    start, end = (dynasty_value.value(outlook, 150.0, season_left=left, goal="now")
                  for left in (1.0, 0.0))
    assert start > end > 0.0
    assert start == pytest.approx(
        dynasty_value.value([200.0] + [0.0] * 5, 150.0, season_left=1.0, goal="now"))


def test_a_player_below_the_line_is_worth_something_but_less_the_further_he_is():
    values = [_worth(points, 23) for points in (150.0, 120.0, 60.0, 0.0)]
    assert values == sorted(values, reverse=True)
    assert values[2] > 0.0 == values[3]


def test_a_position_with_no_replacement_starter_is_worth_its_points():
    assert dynasty_value.value([100.0] * 6, 0.0, season_left=1.0) == pytest.approx(
        100.0 * dynasty_value.SCALE["years"])
