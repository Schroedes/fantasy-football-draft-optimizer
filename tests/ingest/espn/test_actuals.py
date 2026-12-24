import pytest

from ffdo.ingest.espn import actuals


class _CW:
    """Minimal crosswalk stand-in matching the real Crosswalk dataclass
    shape: a plain `.espn_to_sleeper` dict, looked up with `.get`."""
    def __init__(self, m): self.espn_to_sleeper = m


def _row(period, points, *, season=2026, source=0):
    return {"statSourceId": source, "seasonId": season, "scoringPeriodId": period,
            "statSplitTypeId": 1 if period else 0, "appliedTotal": points}


# What a payload holds during week 10: weekly rows for weeks 9 and 10 only,
# season totals (this season's includes week 10 so far), and projections.
_LAST_SEASON = _row(0, 366.9, season=2025)
_PROJECTIONS = [_row(10, 21.0, source=1), _row(0, 310.0, source=1)]
_ROWS = [_row(10, 30.0), _row(9, 15.0), _row(0, 285.0), _LAST_SEASON, *_PROJECTIONS]


def _points(rows, through_week=9, crosswalk=None):
    mroster = {"teams": [{"roster": {"entries": [
        {"playerId": 1001, "playerPoolEntry": {"player": {"stats": rows}}}]}}]}
    return actuals.points_so_far(
        mroster, crosswalk or _CW({"1001": "s1"}), season=2026, through_week=through_week)


def test_counts_the_whole_season_up_to_the_cutoff():
    assert _points(_ROWS) == {"s1": 255.0}      # 285 without week 10's 30


def test_row_order_does_not_matter():
    assert _points(_ROWS[::-1]) == {"s1": 255.0}


def test_counts_both_weekly_rows_once_they_are_final():
    assert _points(_ROWS, through_week=10) == {"s1": 285.0}


def test_a_player_on_bye_last_week_keeps_his_season():
    assert _points([_row(10, 12.0), _row(0, 240.0), _LAST_SEASON]) == {"s1": 228.0}


def test_a_player_who_has_not_played_this_week_keeps_his_season():
    assert _points([_row(9, 15.0), _row(0, 255.0)]) == {"s1": 255.0}


@pytest.mark.parametrize("rows", [
    [],
    [_row(9, 15.0), _LAST_SEASON, *_PROJECTIONS],
])
def test_a_player_without_a_season_total_is_left_out(rows):
    assert _points(rows) == {}


def test_no_points_before_a_week_is_final():
    assert _points([_row(1, 18.4), _row(0, 18.4)], through_week=0) == {}


def test_crosswalk_miss_is_skipped():
    assert _points(_ROWS, crosswalk=_CW({})) == {}
