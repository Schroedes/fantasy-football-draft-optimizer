"""How the other teams in a snake draft pick, fitted to real drafts.

Used by the "Room ADP mix" option (engine/snake_mix.py); the usual board keeps
the simpler model in engine/market.py. Everything here works on many simulated
drafts at once: a row is one simulation, a column one player or position.

The numbers come from 13 real drafts (scripts/research/opponents.py), and
predicted the picks better than the simpler model in 146 of 147 other drafts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np

from ffdo.domain.constants import OFFENSE_POSITIONS
from ffdo.engine.replacement import FLEX_ELIGIBILITY

# A pick's odds fall with exp(-ADP / spread), and the spread grows by the pick.
SPREAD_START: Final = 1.87
SPREAD_PER_PICK: Final = 0.127

# What a filled position takes off those odds (as a power of e), by need state:
# only a FLEX spot open, first bench tier, deeper bench.
NEED: Final[Mapping[str, tuple[float, float, float]]] = {
    "QB": (0.0, -1.17, -1.51),
    "RB": (-0.72, -0.51, -1.08),
    "WR": (-0.50, -0.45, -0.95),
    "TE": (-1.03, -0.96, -1.60),
}
MOST_ROSTERED: Final[Mapping[str, int]] = {
    "QB": 3, "RB": 8, "WR": 8, "TE": 3, "K": 1, "DEF": 1}
IN_REACH = 60  # the fit looked at this many of the best players left by ADP

STARTER, FLEX, BENCH, DEEP_BENCH = range(4)  # need states


@dataclass(frozen=True, slots=True)
class RosterShape:
    """A league's roster, as one entry per position in `positions`."""
    positions: tuple[str, ...]
    dedicated: np.ndarray
    flex: np.ndarray  # how many of the flexible spots take the position
    flex_spots: int
    first_bench: np.ndarray  # players beyond the dedicated spots before DEEP_BENCH
    need: np.ndarray  # [position, need state]


def roster_shape(league) -> RosterShape:
    slots = league.starting_slots
    flexible = [FLEX_ELIGIBILITY[slot] for slot in slots if slot in FLEX_ELIGIBILITY]
    positions = tuple(sorted(OFFENSE_POSITIONS | {
        slot for slot in slots if slot not in FLEX_ELIGIBILITY}))
    flex = [sum(pos in eligible for eligible in flexible) for pos in positions]
    return RosterShape(
        positions=positions,
        dedicated=np.array([slots.count(pos) for pos in positions]),
        flex=np.array(flex),
        flex_spots=len(flexible),
        # The fit had no superflex league. There, the bench starts one QB later.
        first_bench=np.array([
            2 if pos in ("RB", "WR") else 1 + (spots if pos == "QB" else 0)
            for pos, spots in zip(positions, flex, strict=True)]),
        need=np.array([(0.0, *NEED.get(pos, (0.0, 0.0, 0.0))) for pos in positions]))


def need_state(counts: np.ndarray, shape: RosterShape) -> np.ndarray:
    """STARTER, FLEX, BENCH or DEEP_BENCH: where one more player at each
    position would go. `counts` holds the players per [simulation, position]."""
    extra = counts - shape.dedicated
    flex_used = np.clip(extra, 0, shape.flex).sum(axis=1, keepdims=True)
    return np.select(
        [extra < 0,
         (extra < shape.flex) & (flex_used < shape.flex_spots),
         extra < shape.first_bench],
        [STARTER, FLEX, BENCH], DEEP_BENCH)


def room_picks(
    adp: np.ndarray, pos: np.ndarray, gone: np.ndarray, counts: np.ndarray,
    pick_no: int, shape: RosterShape, rng: np.random.Generator,
) -> np.ndarray:
    """The column of the player one opponent takes in each simulation, or -1.

    `adp` ascends, `pos` indexes `shape.positions`, `gone` is
    [simulation, player] and `counts` that opponent's roster."""
    # Nobody past the widest reach can be picked, so don't draw for them.
    width = min(len(adp), int(gone.sum(axis=1).max(initial=0)) + IN_REACH)
    adp, pos, left = adp[:width], pos[:width], ~gone[:, :width]
    most = np.array([MOST_ROSTERED.get(p, np.inf) for p in shape.positions])
    allowed = left & (left.cumsum(axis=1) <= IN_REACH) & (counts < most)[:, pos]

    need = shape.need[np.arange(len(shape.positions)), need_state(counts, shape)]
    spread = SPREAD_START + SPREAD_PER_PICK * pick_no
    # The highest of odds plus Gumbel noise is a draw with those odds.
    appeal = -adp / spread + need[:, pos] + rng.gumbel(size=allowed.shape)
    picked = np.where(allowed, appeal, -np.inf).argmax(axis=1)
    return np.where(allowed.any(axis=1), picked, -1)


def survival_rates(
    adp: np.ndarray, gone: np.ndarray, pick_no: int, picks: int,
) -> np.ndarray:
    """A quick estimate of who lasts: exp(-rate) is the chance that a player is
    still there after `picks` opponents, the first of them after `pick_no`.
    The rates are such that `picks` players are expected to go."""
    spread = SPREAD_START + SPREAD_PER_PICK * (pick_no + picks / 2)
    first = np.where(gone, np.inf, adp).min(axis=1, keepdims=True)
    odds = np.where(gone, 0.0, np.exp(-(adp - first) / spread))
    low, high = np.zeros((len(gone), 1)), np.full((len(gone), 1), 1e4)
    for _ in range(40):
        middle = (low + high) / 2
        too_many = (1 - np.exp(-middle * odds)).sum(axis=1, keepdims=True) > picks
        high = np.where(too_many, middle, high)
        low = np.where(too_many, low, middle)
    return odds * low
