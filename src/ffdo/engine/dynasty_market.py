"""What the dynasty market would pay: ranks for players, and prices for whole
packages. See docs/superpowers/specs/2026-12-24-dynasty-trade-targets-design.md."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from ffdo.domain.models import DraftPickAsset, ValuedPlayer
from ffdo.engine.pick_value import tertile

# Trading by our values still gained when paying up to this much over market
# price, and lost at 0.30 to 0.40 (scripts/research/dynasty_sim.py, `premium`
# plus `slack`). In log rank: for the 40th-ranked player, take at least the 53rd.
MAX_OVERPAY: Final[float] = 0.25
_RANK_OFFSET: Final[int] = 5  # softens differences among the very top ranks, as in the research


class DynastyMarket:
    def __init__(self, players: Mapping[str, float],
                 picks: Mapping[tuple[int, int, str], float]) -> None:
        self._players = {pid: value for pid, value in players.items() if value > 0}
        self._picks = picks
        self._ascending = sorted(self._players.values())

    def rank(self, player_id: str) -> int | None:
        """1 is the most valuable. None if the market doesn't rank him."""
        value = self._players.get(player_id)
        return None if value is None else self.rank_of(value)

    def rank_of(self, value: float) -> int:
        """The rank a single player worth `value` would have."""
        return len(self._ascending) - bisect_right(self._ascending, value) + 1

    def pick_worth(self, pick: DraftPickAsset, round_size: int) -> float | None:
        """None if the market has no price for that season and round."""
        slot = "mid" if pick.projected_slot is None else tertile(pick.projected_slot, round_size)
        return self._picks.get((int(pick.season), pick.round, slot))

    def package_rank(self, player_ids: Iterable[str], picks: Sequence[DraftPickAsset] = (),
                     *, round_size: int) -> int | None:
        """The rank of a single player worth as much as the whole package.
        None if any part of it has no market price."""
        parts = [self._players.get(pid) for pid in player_ids]
        parts += [self.pick_worth(pick, round_size) for pick in picks]
        if not parts or None in parts:
            return None
        return self.rank_of(sum(parts))

    def our_ranks(self, valued: Mapping[str, ValuedPlayer]) -> dict[str, int]:
        """Our ranking of the same players, so the two can be compared."""
        order = sorted((pid for pid in self._players if pid in valued),
                       key=lambda pid: (-valued[pid].vor, pid))
        return {pid: i + 1 for i, pid in enumerate(order)}


def overpay(paid_rank: int, received_rank: int) -> float:
    """How far above market price a trade is, in log rank. Negative is a bargain."""
    return math.log(received_rank + _RANK_OFFSET) - math.log(paid_rank + _RANK_OFFSET)
