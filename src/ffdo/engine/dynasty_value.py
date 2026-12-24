"""What a player is worth in a dynasty league: this season and the next five.

The dynasty model (engine/dynasty_model.py) forecasts the later seasons.
`season_outlook` is a simpler stand-in, by age alone, for a player it can't
place. `value` turns either into one number: the points above a replacement starter in each season,
averaged over the seasons a manager cares about. See
docs/superpowers/specs/2026-12-24-dynasty-five-year-value-design.md, which also
has the test on past seasons.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from statistics import NormalDist
from typing import Final, Literal

from ffdo.domain.constants import DYNASTY_POINTS_KEPT
from ffdo.domain.models import PlayerProfile

Goal = Literal["years", "now"]  # win now and in the next five seasons, or only now

SEASONS_AHEAD: Final[int] = 5
# How far off an outlook can be (one standard deviation, as a share of a
# replacement starter's points), and how fast that grows with every season.
SPREAD: Final[float] = 0.3
SPREAD_GROWTH: Final[float] = 0.5
# Even when it is nearly over, this season is the best evidence of what a player
# does next. Without this floor, values late in a season predicted later seasons
# worse than the ones they replaced.
LEAST_THIS_SEASON: Final[float] = 0.5
# Pick values, the fair-trade band and the smallest waiver gain are all in
# these points, so values keep the size they had when those were chosen.
SCALE: Final[dict[Goal, float]] = {"years": 2.0, "now": 1.25}

_NORMAL = NormalDist()


def season_outlook(full_season: float, profile: PlayerProfile) -> list[float]:
    """Expected points this season, if healthy, and in each of the next five."""
    kept = DYNASTY_POINTS_KEPT.get(profile.position, {})
    outlook = [full_season]
    for year in range(SEASONS_AHEAD):
        share = 1.0
        if kept and profile.age is not None:
            share = kept[min(max(profile.age + year, min(kept)), max(kept))]
        outlook.append(outlook[-1] * share)
    return outlook


def _expected_above(points: float, replacement: float, spread: float) -> float:
    """Expected points above replacement. Never negative: whoever turns out
    worse stays on the bench. So a wide spread helps a player near the line,
    who may still become a starter."""
    gap = points - replacement
    if spread <= 0:
        return max(0.0, gap)
    z = gap / spread
    return gap * _NORMAL.cdf(z) + spread * _NORMAL.pdf(z)


def value(
    outlook: Sequence[float],
    replacement: float,
    *,
    season_left: float,
    out_for_season: bool = False,
    goal: Goal = "years",
    later: Sequence[float] | None = None,
) -> float:
    """`later` is the dynasty model's forecast of the points above replacement
    in each later season. It replaces the outlook for those seasons.
    `season_left` is the share of this season still to play.

    For "years", each later season counts in full, and this one for what is
    left of it, but at least LEAST_THIS_SEASON. For "now", only the next
    season's worth of games counts. A player who is out for the season loses
    the part still to play, and no more."""
    if goal == "years":
        weights = [max(season_left, LEAST_THIS_SEASON), *[1.0] * (len(outlook) - 1)]
    else:
        weights = [season_left, 1.0 - season_left]
    total = 0.0
    for year, (points, weight) in enumerate(zip(outlook, weights, strict=False)):
        if year and later is not None:
            total += weight * later[year - 1]
            continue
        if points <= 0:
            continue
        counted = weight - season_left if year == 0 and out_for_season else weight
        spread = SPREAD * replacement * math.sqrt(1.0 + SPREAD_GROWTH * year)
        total += counted * _expected_above(points, replacement, spread)
    return SCALE[goal] * total / sum(weights)
