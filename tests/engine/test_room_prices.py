"""What the room usually pays, and the 50/50 mix with our own value."""

import numpy as np
import pytest

from ffdo.domain.models import LeagueProfile, PastAuction, PastSale, PlayerProfile, ValuedPlayer
from ffdo.engine import auction
from ffdo.ingest import projections, snapshot

ONE_QB = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX")
SUPERFLEX = (*ONE_QB, "SUPER_FLEX")


def _league(slots=ONE_QB, bench=5, teams=12, budget=200):
    return LeagueProfile(league_id="x", season=2026, num_teams=teams,
                         roster_positions=(*slots, *("BN",) * bench),
                         scoring_settings={}, budget=budget)


def _money(adp):
    return max(1.0, 0.5 + 300 / (adp + 4))


def _past(season=2025, slots=ONE_QB, budget=200, qb_price=None, scale=1.0, teams=12):
    """A tidy auction where the price depends on ADP alone."""
    sales = []
    for i in range(teams * 12):
        position = ("RB", "WR", "QB", "WR", "RB", "TE")[i % 6]
        price = _money(i + 1)
        if position == "QB" and qb_price is not None:
            price = qb_price
        price = max(1, round((1 + (price - 1) * scale) * budget / 200))
        sales.append(PastSale(position=position, amount=price, adp=float(i + 1)))
    return PastAuction(season=season, num_teams=teams, budget=budget,
                       starting_slots=slots, sales=tuple(sales))


def _valued(players):
    """players: id -> (position, vor)."""
    return {pid: ValuedPlayer(
        profile=PlayerProfile(player_id=pid, first_name="P", last_name=pid, position=pos,
                              team="X", age=25, years_exp=3, injury_status=None, active=True),
        projected_points=0.0, adjusted_points=0.0, vor=vor, tier=1, adjustments={})
        for pid, (pos, vor) in players.items()}


def _pool(n=200):
    order = ("RB", "WR", "QB", "WR", "RB", "TE")
    return (_valued({f"p{i}": (order[i % 6], 150.0 - i) for i in range(n)}),
            {f"p{i}": float(i + 1) for i in range(n)})


def test_no_past_auctions_means_no_curve():
    assert auction.fit_room_curve([], _league()) is None


def test_the_curve_gives_back_what_the_room_paid():
    curve = auction.fit_room_curve([_past()], _league())
    for adp in (5, 20, 50):
        assert curve.price(adp, "RB") == pytest.approx(_money(adp), rel=0.15)


def test_a_player_without_adp_costs_a_last_round_price():
    curve = auction.fit_room_curve([_past()], _league())
    assert curve.price(None, "WR") == curve.price(260, "WR") < 2.5


def test_a_different_budget_does_not_change_the_curve():
    a = auction.fit_room_curve([_past()], _league())
    b = auction.fit_room_curve([_past(budget=1000)], _league())
    assert b.price(10, "RB") == pytest.approx(a.price(10, "RB"), rel=0.03)


def test_a_superflex_year_does_not_set_one_quarterback_prices():
    normal = auction.fit_room_curve([_past(2024, qb_price=5)], _league())
    mixed = auction.fit_room_curve(
        [_past(2025, SUPERFLEX, qb_price=60, scale=0.5), _past(2024, qb_price=5)], _league())
    assert mixed.seasons == (2024, 2025)
    assert mixed.price(9, "QB") == pytest.approx(normal.price(9, "QB"), rel=0.1)
    # Its other prices were squeezed by the quarterback money, and are put back.
    # Not exactly: with another starter per team, the same ADP is worth more.
    assert mixed.price(8, "RB") == pytest.approx(normal.price(8, "RB"), rel=0.15)


def test_a_superflex_year_with_only_quarterback_sales_is_left_out():
    odd = PastAuction(2025, 12, 200, SUPERFLEX, (PastSale("QB", 50, 3.0),))
    assert auction.fit_room_curve([odd, _past(2024)], _league()).seasons == (2024,)


def test_only_seasons_of_the_other_kind_means_no_curve():
    assert auction.fit_room_curve([_past(2025, SUPERFLEX)], _league()) is None


def test_the_price_is_halfway_between_ours_and_the_rooms():
    valued, adp = _pool()
    league = _league()
    ours = auction.baseline_prices(valued, league)
    mix = auction.mix_with_room(ours, valued, adp, auction.fit_room_curve([_past()], league), league)
    assert mix.ours == ours
    for pid in valued:
        assert mix.prices[pid] == pytest.approx((ours[pid] + mix.room[pid]) / 2)


@pytest.mark.parametrize("budget", [200, 1000])
def test_the_rooms_prices_use_up_its_money(budget):
    valued, adp = _pool()
    league = _league(budget=budget)
    mix = auction.mix_with_room(auction.baseline_prices(valued, league), valued, adp,
                                auction.fit_room_curve([_past()], league), league)
    bought = sorted(mix.room.values(), reverse=True)[:12 * 12]
    assert sum(bought) == pytest.approx(12 * budget)


def test_kickers_and_defenses_keep_our_price():
    valued, adp = _pool()
    valued |= _valued({"k": ("K", 10.0), "d": ("DEF", 12.0)})
    league = _league((*ONE_QB, "K", "DEF"))
    ours = auction.baseline_prices(valued, league)
    mix = auction.mix_with_room(ours, valued, adp, auction.fit_room_curve([_past()], league), league)
    assert mix.prices["k"] == ours["k"] and mix.prices["d"] == ours["d"]
    assert "k" not in mix.room and "d" not in mix.room


@pytest.mark.parametrize("adjusted, ceiling, bid", [
    (41.0, 188, 37),   # 1 + 0.9 x 40
    (11.0, 188, 10),
    (1.0, 188, 1),
    (1.9, 188, 1),
    (41.0, 20, 20),    # never more than you can bid
    (41.0, 0, 0),      # roster full
])
def test_the_bid_is_ten_percent_under_in_whole_dollars(adjusted, ceiling, bid):
    assert auction.suggested_bid(adjusted, ceiling) == bid


# -- the real P-Vegas auctions in the snapshot ------------------------------

def _real_auctions():
    history = snapshot.load("league_history")
    out = []
    for year in (2022, 2023, 2024, 2025):
        raw = snapshot.load(f"projections_{year}_CONTAMINATED")
        _, market = projections.parse(raw, year, allow_contaminated=True)
        picks = history["drafts"][str(year)]["picks"]
        slots = history["leagues"][str(year)]["roster_positions"]
        sales = []
        for pick in picks:
            if pick["metadata"]["position"] not in ("QB", "RB", "WR", "TE"):
                continue
            adp = market.get(pick["player_id"])
            adp = adp.adp.get("half_ppr", 999.0) if adp else 999.0
            sales.append(PastSale(pick["metadata"]["position"], int(pick["metadata"]["amount"]),
                                  adp if adp < 999 else None))
        out.append(PastAuction(year, 12, 200, tuple(s for s in slots if s != "BN"), tuple(sales)))
    return out


def test_the_curve_predicts_a_real_season_it_has_not_seen():
    real = _real_auctions()
    for held_out in real[:3]:  # 2025 was superflex
        league = _league(held_out.starting_slots)
        curve = auction.fit_room_curve([a for a in real if a is not held_out], league)
        paid = np.array([s.amount for s in held_out.sales], float)
        predicted = np.array([curve.price(s.adp, s.position) for s in held_out.sales])
        assert np.corrcoef(paid, predicted)[0, 1] > 0.9, held_out.season
        assert np.abs(paid - predicted).mean() < 4, held_out.season


def test_the_dearest_players_are_not_priced_below_what_they_really_cost():
    real = _real_auctions()[:3]
    curve = auction.fit_room_curve(real, _league(real[0].starting_slots))
    top = [s for a in real for s in a.sales if s.adp is not None and s.adp <= 4]
    paid = np.mean([s.amount for s in top])
    assert np.mean([curve.price(s.adp, s.position) for s in top]) == pytest.approx(paid, abs=5)


def test_real_room_prices_never_rise_as_adp_gets_worse():
    curve = auction.fit_room_curve(_real_auctions(), _league())
    for position in ("QB", "RB", "WR", "TE"):
        prices = [curve.price(adp, position) for adp in range(1, 261)]
        assert all(a >= b - 0.01 for a, b in zip(prices, prices[1:])), position
