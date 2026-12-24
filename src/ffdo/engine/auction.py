"""Auction valuation: baseline dollars, what the room usually pays, live inflation, and bids."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from ffdo.domain.constants import OFFENSE_POSITIONS
from ffdo.domain.models import DraftState, PastAuction, ValuedPlayer
from ffdo.engine.replacement import FLEX_ELIGIBILITY

MIN_BID = 1

# How far under the adjusted price to bid. See section 4 of
# docs/research/optimizer-research-report.md.
BID_DISCOUNT = 0.10

# The room curve's scale and shape, as in scripts/research/pool_auction.py,
# but fitted to dollars instead of log dollars -- see `fit_room_curve`.
_CURVE_BUDGET = 200
_CURVE_STARTERS = 96  # 12 teams with 8 starters each
_CURVE_POSITIONS = ("QB", "RB", "TE")  # each against WR
_LAST_ADP = 260.0  # beyond this, and for players without an ADP
_ADP_GRID = np.arange(1.0, _LAST_ADP + 1)


def baseline_prices(
    valued: Mapping[str, ValuedPlayer],
    league,
) -> dict[str, float]:
    """Fair prices in an efficient market, summing to the league budget.

    Negative VOR is clamped to zero before summing; without that, deep bench
    players deflate the dollar-per-VOR scale for everyone. The $1-per-slot
    floor is reserved up front so the model never produces prices the league
    literally cannot pay.
    """
    total_slots = league.num_teams * league.roster_size
    discretionary = league.num_teams * league.budget - total_slots * MIN_BID

    surplus = sorted(
        ((pid, max(0.0, vp.vor)) for pid, vp in valued.items()),
        key=lambda kv: kv[1], reverse=True,
    )[:total_slots]
    total_vor = sum(v for _, v in surplus)
    per_vor = discretionary / total_vor if total_vor > 0 else 0.0

    return {pid: MIN_BID + max(0.0, vp.vor) * per_vor
            for pid, vp in valued.items()}


def _curve_inputs(adp: Sequence[float | None], positions: Sequence[str],
                  starters: Sequence[int]) -> np.ndarray:
    """One row per player: a cubic in log ADP, plus a level and a slope for
    each position. ADP counts relative to the league's starting spots."""
    capped = np.clip([_LAST_ADP if a is None else a for a in adp], 1.0, _LAST_ADP)
    log_adp = np.log(capped / np.asarray(starters, dtype=float) * _CURVE_STARTERS + 4)
    columns = [np.ones(len(capped)), log_adp, log_adp ** 2, log_adp ** 3]
    for position in _CURVE_POSITIONS:
        is_position = np.array([p == position for p in positions], dtype=float)
        columns += [is_position, is_position * log_adp]
    return np.stack(columns, axis=1)


def _offense_starters(starting_slots: Sequence[str], num_teams: int) -> int:
    return num_teams * sum(1 for slot in starting_slots
                           if slot in OFFENSE_POSITIONS or slot in FLEX_ELIGIBILITY)


def _starts_two_quarterbacks(starting_slots: Sequence[str]) -> bool:
    return sum(1 for slot in starting_slots
               if slot == "QB" or "QB" in FLEX_ELIGIBILITY.get(slot, ())) >= 2


@dataclass(frozen=True, slots=True)
class RoomCurve:
    """What a room usually pays at each ADP, learned from its past auctions."""
    seasons: tuple[int, ...]
    # Position -> dollars out of a $200 budget at each of `_ADP_GRID`.
    dollars: Mapping[str, np.ndarray]

    def price(self, adp: float | None, position: str) -> float:
        return float(np.interp(_LAST_ADP if adp is None else adp,
                               _ADP_GRID, self.dollars[position]))


def fit_room_curve(past: Sequence[PastAuction], league) -> RoomCurve | None:
    """The room's price curve, or None if no past auction is comparable.

    Quarterbacks cost far more in leagues that can start two. A season that
    differs from this one in that loses its quarterback sales, and its other
    prices are rescaled to the money those positions get in seasons like this
    one. Without any such season there is nothing to rescale to.
    """
    two_quarterbacks = _starts_two_quarterbacks(league.starting_slots)
    alike, different = [], []
    for auction in past:
        # $1 of a $1000 budget is 20 cents here, but nobody can pay less than $1.
        prices = np.maximum(
            [s.amount * _CURVE_BUDGET / auction.budget for s in auction.sales], MIN_BID)
        same = _starts_two_quarterbacks(auction.starting_slots) == two_quarterbacks
        (alike if same else different).append((auction, prices))
    if not alike:
        return None

    def others_money(auction: PastAuction, prices: np.ndarray) -> float:
        """Dollars above the minimum per team, for everyone but quarterbacks."""
        paid = sum(p - MIN_BID for s, p in zip(auction.sales, prices) if s.position != "QB")
        return paid / auction.num_teams

    different = [season for season in different if others_money(*season) > 0]
    usual = float(np.mean([others_money(*season) for season in alike]))
    adp, positions, starters, paid = [], [], [], []
    for auction, prices in alike + different:
        rescaled = _starts_two_quarterbacks(auction.starting_slots) != two_quarterbacks
        factor = usual / others_money(auction, prices) if rescaled else 1.0
        spots = _offense_starters(auction.starting_slots, auction.num_teams)
        for sale, price in zip(auction.sales, prices):
            if rescaled and sale.position == "QB":
                continue
            adp.append(sale.adp)
            positions.append(sale.position)
            starters.append(spots)
            paid.append(MIN_BID + (price - MIN_BID) * factor)

    inputs = _curve_inputs(adp, positions, starters)
    target = np.array(paid) - MIN_BID

    def above_minimum(weights: np.ndarray, at: np.ndarray) -> np.ndarray:
        return np.exp(np.clip(at @ weights, -20.0, 10.0)) - 0.5

    # Start from the easy fit, in log dollars, which misses by about $8 on the
    # first few picks, then minimize the miss in dollars. The touch of ridge
    # keeps a position nobody bought from breaking the solve.
    start = np.linalg.solve(inputs.T @ inputs + 1e-3 * np.eye(inputs.shape[1]),
                            inputs.T @ np.log(target + 0.5))
    weights = least_squares(lambda w: above_minimum(w, inputs) - target, start).x

    spots = _offense_starters(league.starting_slots, league.num_teams)
    dollars = {}
    for position in OFFENSE_POSITIONS:
        curve = above_minimum(weights, _curve_inputs(
            _ADP_GRID, [position] * len(_ADP_GRID), [spots] * len(_ADP_GRID)))
        # Never beyond what the room has ever paid, and never cheaper for a
        # better ADP: at the ends of the data a cubic can do either.
        curve = MIN_BID + np.clip(curve, 0.0, target.max())
        dollars[position] = np.maximum.accumulate(curve[::-1])[::-1]
    return RoomCurve(
        seasons=tuple(sorted(auction.season for auction, _ in alike + different)),
        dollars=dollars)


@dataclass(frozen=True, slots=True)
class RoomMix:
    """Prices halfway between our value and what the room usually pays."""
    seasons: tuple[int, ...]
    ours: Mapping[str, float]
    room: Mapping[str, float]  # QBs, RBs, WRs and TEs only
    prices: Mapping[str, float]


def mix_with_room(
    ours: Mapping[str, float],
    valued: Mapping[str, ValuedPlayer],
    adp: Mapping[str, float],
    curve: RoomCurve,
    league,
) -> RoomMix:
    """The room's curve is scaled so that the players who will be bought use up
    its money, with $1 kept back for each kicker and defense. Those two keep
    our price: the room's says nothing about them."""
    raw = {pid: curve.price(adp.get(pid), vp.profile.position) - MIN_BID
           for pid, vp in valued.items() if vp.profile.position in OFFENSE_POSITIONS}
    total_slots = league.num_teams * league.roster_size
    offense_slots = total_slots - league.num_teams * sum(
        1 for slot in league.starting_slots
        if slot not in OFFENSE_POSITIONS and slot not in FLEX_ELIGIBILITY)
    spendable = league.num_teams * league.budget - total_slots * MIN_BID
    bought = sum(sorted(raw.values(), reverse=True)[:offense_slots])
    scale = spendable / bought if bought > 0 else 0.0
    room = {pid: MIN_BID + dollars * scale for pid, dollars in raw.items()}
    return RoomMix(
        seasons=curve.seasons, ours=ours, room=room,
        prices={pid: (price + room.get(pid, price)) / 2 for pid, price in ours.items()})


def suggested_bid(adjusted: float, ceiling: int) -> int:
    """The highest whole-dollar bid that is still 10% under the adjusted price,
    counting only the dollars above the $1 minimum."""
    under = MIN_BID + (adjusted - MIN_BID) * (1 - BID_DISCOUNT)
    return min(ceiling, math.floor(round(under, 6)))


def inflation_factor(
    baseline: Mapping[str, float],
    state: DraftState,
    league,
) -> float:
    """Remaining money divided by remaining value.

    Above 1.0 means the room has underspent and everything left will cost more
    than fair. Below 1.0 means bargains are available.
    """
    total_budget = league.num_teams * league.budget
    spent = sum(state.spent_by_roster().values())
    drafted = state.drafted_player_ids()

    remaining_money = total_budget - spent
    total_slots = league.num_teams * league.roster_size
    slots_left = max(1, total_slots - len(drafted))

    remaining = sorted(
        (price for pid, price in baseline.items() if pid not in drafted),
        reverse=True,
    )[:slots_left]
    remaining_value = sum(remaining)
    if remaining_value <= 0:
        return 1.0
    return remaining_money / remaining_value


def max_bid(spent: int, slots_filled: int, league) -> int:
    """The most you can bid and still fill every remaining roster slot."""
    remaining_budget = league.budget - spent
    slots_left = league.roster_size - slots_filled
    if slots_left <= 0:
        return 0
    return max(0, remaining_budget - (slots_left - 1) * MIN_BID)



@dataclass(frozen=True, slots=True)
class RosterNeeds:
    drafted_count: Mapping[str, int]
    dedicated_count: Mapping[str, int]
    dedicated_need: Mapping[str, int]
    flex_positions: frozenset[str]
    flex_total: int
    flex_remaining: int
    bench_total: int
    bench_remaining: int
    undetermined: int


def compute_roster_needs(
    valued: Mapping[str, ValuedPlayer],
    state: DraftState,
    league,
    roster_id: int | None,
) -> RosterNeeds:
    """Your remaining roster needs, broken into dedicated/FLEX/BENCH.

    Shared by `positional_budget()` and `planner.optimal_plan()` so both
    features agree, by construction, on what "your remaining needs" means.
    """
    your_picks = ([p for p in state.picks if p.roster_id == roster_id]
                  if roster_id is not None else [])

    dedicated_count = {pos: league.roster_positions.count(pos)
                       for pos in OFFENSE_POSITIONS}
    drafted_count = dict.fromkeys(OFFENSE_POSITIONS, 0)
    undetermined = 0
    for pick in your_picks:
        vp = valued.get(pick.player_id)
        if vp is None or vp.profile.position not in OFFENSE_POSITIONS:
            undetermined += 1
            continue
        drafted_count[vp.profile.position] += 1

    dedicated_need = {
        pos: max(0, dedicated_count[pos] - min(dedicated_count[pos], drafted_count[pos]))
        for pos in OFFENSE_POSITIONS
    }
    flex_positions = frozenset(
        pos for slot in league.roster_positions if slot in FLEX_ELIGIBILITY
        for pos in FLEX_ELIGIBILITY[slot]
    )
    flex_eligible_leftover = sum(
        max(0, drafted_count[pos] - dedicated_count[pos])
        for pos in OFFENSE_POSITIONS if pos in flex_positions)
    non_flex_leftover = sum(
        max(0, drafted_count[pos] - dedicated_count[pos])
        for pos in OFFENSE_POSITIONS if pos not in flex_positions)

    flex_total = sum(1 for slot in league.roster_positions
                     if slot in FLEX_ELIGIBILITY)
    bench_total = league.roster_positions.count("BN")
    flex_remaining = max(0, flex_total - flex_eligible_leftover)
    bench_spill = max(0, flex_eligible_leftover - flex_total) + non_flex_leftover
    bench_remaining = max(0, bench_total - bench_spill - undetermined)

    return RosterNeeds(
        drafted_count=drafted_count, dedicated_count=dedicated_count,
        dedicated_need=dedicated_need, flex_positions=flex_positions,
        flex_total=flex_total, flex_remaining=flex_remaining,
        bench_total=bench_total, bench_remaining=bench_remaining,
        undetermined=undetermined,
    )


def position_caps(league, needs: RosterNeeds) -> dict[str, int]:
    """How many MORE players of each position the plan may add.

    Cap = 2 x (dedicated slots for that position + flex slot instances
    that position is eligible for), counting what you've already drafted
    against the cap. Dedicated and FLEX assignments can never exceed this
    by construction -- it only ever actually constrains BENCH picks.
    """
    remaining: dict[str, int] = {}
    for pos in OFFENSE_POSITIONS:
        flex_slots_for_pos = sum(
            1 for slot in league.roster_positions
            if slot in FLEX_ELIGIBILITY and pos in FLEX_ELIGIBILITY[slot]
        )
        starting_spots = needs.dedicated_count[pos] + flex_slots_for_pos
        cap = 2 * starting_spots
        remaining[pos] = max(0, cap - needs.drafted_count[pos])
    return remaining

def positional_budget(
    valued: Mapping[str, ValuedPlayer],
    baseline: Mapping[str, float],
    factor: float,
    state: DraftState,
    league,
    roster_id: int | None,
    your_dollars_left: float,
) -> dict[str, dict[str, float]]:
    """Recommended $ per position to fill your remaining roster slots.

    Dedicated slots (e.g. a plain "RB" slot) only ever take that exact
    position. FLEX-eligible slots are priced from the best remaining
    players at any flex-eligible position, after dedicated slots have
    already claimed their share -- so FLEX (a real starting spot that
    scores every week) gets a real market price, not a floor. Bench slots
    carry no positional preference and score nothing, so they stay a flat
    $1/slot reserve. `roster_id=None` (unresolved on the tracked league) is
    a fresh roster -- zero drafted -- the same fallback the board applies
    to max-bid elsewhere.
    """
    needs = compute_roster_needs(valued, state, league, roster_id)
    drafted = state.drafted_player_ids()
    available = [vp for pid, vp in valued.items() if pid not in drafted]

    raw: dict[str, float] = {}
    pos_leftover_pool: dict[str, list[float]] = {}
    for pos in OFFENSE_POSITIONS:
        need = needs.dedicated_need[pos]
        pool = sorted(
            (max(MIN_BID, baseline.get(vp.profile.player_id, 1.0) * factor)
             for vp in available if vp.profile.position == pos),
            reverse=True,
        )
        raw[pos] = sum(pool[:need])
        pos_leftover_pool[pos] = pool[need:]

    flex_candidates = sorted(
        (price for pos in needs.flex_positions for price in pos_leftover_pool.get(pos, [])),
        reverse=True,
    )[:needs.flex_remaining]
    raw_flex = sum(flex_candidates)
    raw_bench = MIN_BID * needs.bench_remaining

    total_raw = sum(raw.values()) + raw_flex + raw_bench
    scale = your_dollars_left / total_raw if total_raw > 0 else 0.0

    out: dict[str, dict[str, float]] = {
        pos: {
            "recommended": round(raw[pos] * scale, 1),
            "slots_open": needs.dedicated_need[pos],
        }
        for pos in OFFENSE_POSITIONS
    }
    out["FLEX"] = {
        "recommended": round(raw_flex * scale, 1),
        "slots_open": needs.flex_remaining,
    }
    out["BENCH"] = {
        "recommended": round(raw_bench * scale, 1),
        "slots_open": needs.bench_remaining,
    }
    return out
