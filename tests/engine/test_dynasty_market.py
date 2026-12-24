import pytest

from ffdo.domain.models import DraftPickAsset, PlayerProfile, ValuedPlayer
from ffdo.engine.dynasty_market import MAX_OVERPAY, DynastyMarket, overpay

_MARKET = DynastyMarket(
    {"a": 100.0, "b": 80.0, "c": 60.0, "d": 40.0, "nobody": 0.0},
    {(2027, 1, "early"): 90.0, (2027, 1, "mid"): 50.0, (2027, 1, "late"): 30.0})


def _pick(slot, season=2027):
    return DraftPickAsset(season=season, round=1, projected_slot=slot, current_owner_roster_id=1,
                          original_roster_id=1, via_team_name=None)


def _vp(pid, vor):
    prof = PlayerProfile(player_id=pid, first_name="", last_name=pid, position="WR", team="X",
                         age=25, years_exp=3, injury_status=None, active=True)
    return ValuedPlayer(profile=prof, projected_points=vor, adjusted_points=vor, vor=vor,
                        tier=1, adjustments={})


def test_ranks_start_at_one_and_skip_players_the_market_gives_nothing():
    assert [_MARKET.rank(p) for p in ("a", "b", "c", "d", "nobody", "unknown")] == [1, 2, 3, 4, None, None]


def test_a_package_ranks_like_one_player_worth_as_much():
    assert _MARKET.package_rank(["b"], round_size=12) == _MARKET.rank("b") == 2
    assert _MARKET.package_rank(["c", "d"], round_size=12) == 1        # 100, level with a
    assert _MARKET.package_rank(["d"], [_pick(None)], round_size=12) == 2   # 90


@pytest.mark.parametrize("slot, rank", [(1, 2), (6, 4), (12, 5), (None, 4)])
def test_a_pick_is_priced_by_its_projected_slot_or_as_a_mid_one(slot, rank):
    assert _MARKET.package_rank([], [_pick(slot)], round_size=12) == rank


def test_a_package_with_an_unpriced_part_has_no_rank():
    assert _MARKET.package_rank(["a", "unknown"], round_size=12) is None
    assert _MARKET.package_rank(["a"], [_pick(1, season=2035)], round_size=12) is None
    assert _MARKET.package_rank([], round_size=12) is None


def test_our_ranks_cover_the_same_players_as_the_markets():
    valued = {"a": _vp("a", -5), "b": _vp("b", 30), "c": _vp("c", 10), "kicker": _vp("kicker", 99)}
    assert _MARKET.our_ranks(valued) == {"b": 1, "c": 2, "a": 3}


def test_the_limit_is_the_prices_the_research_tested():
    # Giving the 40th-ranked player: 47th to 53rd gained, 56th and worse lost.
    assert 0 < overpay(40, 47) < MAX_OVERPAY
    assert overpay(40, 52) < MAX_OVERPAY < overpay(40, 56)
    assert overpay(40, 30) < 0
