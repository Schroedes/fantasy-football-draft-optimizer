"""What a Sleeper league paid in its past auctions, walked back through
`previous_league_id`, with each player's ADP from that season.

The projections feed is overwritten during the season, but its ADP is fixed at
draft time (see ffdo.ingest.projections), so it is safe to read years later.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from ffdo.domain.constants import OFFENSE_POSITIONS
from ffdo.domain.models import NON_STARTING_SLOTS, MarketADP, PastAuction, PastSale
from ffdo.ingest import projections
from ffdo.ingest.client import PROJECTIONS, V1, SleeperClient
from ffdo.ingest.draft import _as_int

# A room that left more unspent than this didn't bid in earnest.
_MIN_SHARE_SPENT = 0.85
_MIN_SHARE_WITH_ADP = 0.5
# With fewer, as when most players are kept, the top of the curve is a guess.
_MIN_SALES_PER_TEAM = 6

# A season Sleeper no longer has, or answers for in an unexpected shape. An
# outage is not among them: it raises, so that the caller can try again.
_UNREADABLE = (httpx.HTTPStatusError, KeyError, TypeError, ValueError, AttributeError)

_log = logging.getLogger(__name__)


def read(
    sleeper: SleeperClient,
    league_id: str,
    *,
    adp_means: Callable[[Mapping[str, MarketADP]], Mapping[str, float]],
    max_seasons: int = 5,
) -> list[PastAuction]:
    """The usable auctions from up to `max_seasons` seasons before this one,
    newest first. `adp_means` picks the ADP format to price by."""
    out = []
    previous = _previous(sleeper.get_json(f"{V1}/league/{league_id}"))
    for _ in range(max_seasons):
        if previous is None:
            break
        league_id = previous
        try:
            league = sleeper.get_json(f"{V1}/league/{league_id}")
            previous = _previous(league)
        except _UNREADABLE as exc:
            _log.warning("Past league %s is unreadable: %r", league_id, exc)
            break  # nothing says which league came before it
        try:
            auction = _auction(sleeper, league, adp_means)
        except _UNREADABLE as exc:
            _log.warning("Past auction of league %s is unreadable: %r", league_id, exc)
            continue
        if auction is not None:
            out.append(auction)
    return out


def _previous(league: dict[str, Any] | None) -> str | None:
    """Sleeper marks a league's first season with null, "" or "0"."""
    previous = (league or {}).get("previous_league_id")
    return previous if previous and previous != "0" else None


def _auction(sleeper, league, adp_means) -> PastAuction | None:
    draft_id = (league or {}).get("draft_id")
    if not draft_id:
        return None
    draft = sleeper.get_json(f"{V1}/draft/{draft_id}")
    if draft.get("type") != "auction" or draft.get("status") != "complete":
        return None
    settings = draft["settings"]
    num_teams, budget = int(settings["teams"]), int(settings.get("budget") or 0)

    sold, spent = [], 0
    for pick in sleeper.get_json(f"{V1}/draft/{draft_id}/picks"):
        details = pick.get("metadata") or {}
        amount = _as_int(details.get("amount"))
        if amount is None:
            continue
        spent += amount
        # Nobody bid on a keeper, so his price says nothing about the room.
        if details.get("position") in OFFENSE_POSITIONS and not pick.get("is_keeper"):
            sold.append((str(pick["player_id"]), details["position"], amount))
    if (not budget or spent < _MIN_SHARE_SPENT * num_teams * budget
            or len(sold) < _MIN_SALES_PER_TEAM * num_teams):
        return None

    season = int(league["season"])
    _, market = projections.parse(
        sleeper.get_json(f"{PROJECTIONS}/{season}?season_type=regular"
                         "&position[]=QB&position[]=RB&position[]=WR&position[]=TE"),
        season, allow_contaminated=True)
    adp = adp_means(market)
    sales = tuple(PastSale(position=position, amount=amount, adp=adp.get(player_id))
                  for player_id, position, amount in sold)
    # Without this, the unranked would all count as last-round picks.
    if sum(sale.adp is not None for sale in sales) < _MIN_SHARE_WITH_ADP * len(sales):
        return None
    return PastAuction(
        season=season, num_teams=num_teams, budget=budget,
        starting_slots=tuple(slot for slot in league["roster_positions"]
                             if slot not in NON_STARTING_SLOTS),
        sales=sales)
