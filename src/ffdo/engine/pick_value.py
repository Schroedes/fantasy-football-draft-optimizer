"""Gives a draft pick a VOR-equivalent value, fit from real rookie-draft
history (see domain/constants.py::PICK_VALUE_CURVE). Never negative: a pick
costs nothing to hold, so the worst it can be worth is zero. The swappable
seam for sub-project #5, the way engine/dynasty_value.py was for #4."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from ffdo.domain.models import DraftPickAsset

PICK_UNCERTAINTY_DISCOUNT_RATE: Final[float] = 0.20  # per year; a separate,
    # larger discount than dynasty_value.DISCOUNT_RATE (0.15) -- that
    # discounts a KNOWN player's future production, this discounts not
    # knowing who the pick even becomes yet. Not backtested (no ground
    # truth exists for "value assigned at trade time" vs. "value once
    # realized"), same honest posture as DISCOUNT_RATE.

CURVE_ROUND_SIZE: Final[int] = 12  # the curve's rounds and slots are a 12-team draft's


def _tertile(pick_in_round: int, round_size: int) -> str:
    third = max(1, round(round_size / 3))
    if pick_in_round <= third:
        return "early"
    if pick_in_round <= 2 * third:
        return "mid"
    return "late"


def _curve_value(curve: Mapping[int, Mapping], overall: int) -> float:
    """Reads the curve by overall pick, so 2.01 in a 10-team league (11th
    overall) is worth what 1.11 is in a 12-team one."""
    full_rounds, extra = divmod(overall - 1, CURVE_ROUND_SIZE)
    round_data, slot = curve.get(full_rounds + 1, {}), extra + 1
    value = round_data.get("exact", {}).get(slot)
    if value is None:
        value = round_data.get(_tertile(slot, CURVE_ROUND_SIZE))
    if value is None:
        value = round_data.get("round_avg", 0.0)
    return value


def slot_value(
    pick: DraftPickAsset,
    curve: Mapping[int, Mapping],
    *,
    current_season: int,
    round_size: int,
    discount_rate: float = PICK_UNCERTAINTY_DISCOUNT_RATE,
) -> float:
    if pick.projected_slot is not None:
        base = _curve_value(curve, (pick.round - 1) * round_size + pick.projected_slot)
    elif round_size == CURVE_ROUND_SIZE:
        base = curve.get(pick.round, {}).get("round_avg", 0.0)
    else:
        first = (pick.round - 1) * round_size + 1
        base = sum(_curve_value(curve, n) for n in range(first, first + round_size)) / round_size
    years_out = int(pick.season) - current_season
    return max(base, 0.0) / (1.0 + discount_rate) ** max(0, years_out)
