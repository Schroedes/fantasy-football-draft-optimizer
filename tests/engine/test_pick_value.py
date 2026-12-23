import pytest

from ffdo.domain.constants import PICK_VALUE_CURVE
from ffdo.domain.models import DraftPickAsset
from ffdo.engine import pick_value


def _pick(season=2026, round=1, projected_slot=None):
    return DraftPickAsset(
        season=season, round=round, projected_slot=projected_slot,
        current_owner_roster_id=1, original_roster_id=1, via_team_name=None)


def test_exact_slot_used_when_present():
    curve = {1: {"exact": {3: 100.0}, "round_avg": 40.0}}
    pick = _pick(projected_slot=3)
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.0)
    assert result == pytest.approx(100.0)


def test_falls_back_to_tertile_when_exact_slot_missing():
    curve = {1: {"exact": {}, "early": 90.0, "round_avg": 40.0}}
    pick = _pick(projected_slot=2)   # early tertile of a 12-pick round
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.0)
    assert result == pytest.approx(90.0)


def test_falls_back_to_round_avg_when_tertile_missing():
    curve = {1: {"exact": {}, "round_avg": 40.0}}
    pick = _pick(projected_slot=2)
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.0)
    assert result == pytest.approx(40.0)


def test_no_projected_slot_falls_straight_to_round_avg():
    curve = {1: {"exact": {2: 999.0}, "round_avg": 40.0}}
    pick = _pick(projected_slot=None)
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.0)
    assert result == pytest.approx(40.0)


def test_missing_round_returns_zero():
    curve = {1: {"round_avg": 40.0}}
    pick = _pick(round=5, projected_slot=1)
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.0)
    assert result == 0.0


def test_years_out_zero_applies_no_discount():
    curve = {1: {"exact": {1: 100.0}}}
    pick = _pick(season=2026, projected_slot=1)
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.20)
    assert result == pytest.approx(100.0)


def test_years_out_discounts_correctly():
    curve = {1: {"exact": {1: 100.0}}}
    pick = _pick(season=2028, projected_slot=1)   # 2 years out from current_season=2026
    result = pick_value.slot_value(pick, curve, current_season=2026, round_size=12,
                                    discount_rate=0.20)
    assert result == pytest.approx(100.0 / (1.2 ** 2))


@pytest.mark.parametrize("slot, overall_tertile", [(9, "late"), (4, "early")])
def test_tertiles_are_those_of_the_12_team_curve(slot, overall_tertile):
    # In a 9-team round, slot 4 would be "mid"; on the 12-team curve it's "early".
    curve = {1: {"exact": {}, "early": 90.0, "mid": 55.0, "late": 30.0, "round_avg": 20.0}}
    result = pick_value.slot_value(_pick(projected_slot=slot), curve,
                                    current_season=2026, round_size=9, discount_rate=0.0)
    assert result == pytest.approx(curve[1][overall_tertile])


@pytest.mark.parametrize("num_teams", [8, 10, 12, 14])
def test_a_pick_without_a_slot_is_worth_its_own_leagues_round_average(num_teams):
    value = lambda slot, rnd: pick_value.slot_value(
        _pick(round=rnd, projected_slot=slot), PICK_VALUE_CURVE,
        current_season=2026, round_size=num_teams)
    for rnd in (1, 2, 3):
        slots = [value(slot, rnd) for slot in range(1, num_teams + 1)]
        assert value(None, rnd) == pytest.approx(sum(slots) / num_teams, abs=0.1)


def test_real_curve_round_one_exceeds_round_three():
    """Real-magnitude check against the actual fitted curve (Global
    Constraints: at least one test per module must check real magnitude,
    not just direction against a synthetic fixture -- the exact regression
    class that let two bugs into #4's shipped formula)."""
    if 1 not in PICK_VALUE_CURVE or 3 not in PICK_VALUE_CURVE:
        pytest.skip("real curve does not have both round 1 and round 3 data yet")
    round_1_avg = PICK_VALUE_CURVE[1]["round_avg"]
    round_3_avg = PICK_VALUE_CURVE[3]["round_avg"]
    assert round_1_avg > round_3_avg


@pytest.mark.parametrize("num_teams", [8, 10, 12, 14, 16])
def test_real_curve_falls_steadily_from_the_first_pick_to_the_last(num_teams):
    """The curve is fit on 12-team drafts. Other league sizes must read it by
    overall pick, or a 14-team league's 1.13 would be priced above its 1.12."""
    values = [
        pick_value.slot_value(_pick(round=rnd, projected_slot=slot), PICK_VALUE_CURVE,
                              current_season=2026, round_size=num_teams)
        for rnd in range(1, 6) for slot in range(1, num_teams + 1)]
    assert values[0] == pytest.approx(74.0)
    assert min(values) == 0.0
    for earlier, later in zip(values, values[1:]):
        assert later < earlier or earlier == later == 0.0


def test_a_slot_is_read_by_overall_pick_when_the_league_is_not_12_teams():
    # 10 teams: pick 2.01 is 11th overall, which is 1.11 on the 12-team curve.
    curve = {1: {"exact": {11: 22.0}}, 2: {"exact": {1: 5.0}}}
    result = pick_value.slot_value(_pick(round=2, projected_slot=1), curve,
                                    current_season=2026, round_size=10)
    assert result == pytest.approx(22.0)


def test_a_pick_is_never_worth_less_than_nothing():
    curve = {1: {"exact": {1: -30.0}, "round_avg": -10.0}}
    for slot in (1, None):
        assert pick_value.slot_value(_pick(projected_slot=slot), curve,
                                      current_season=2026, round_size=12) == 0.0
