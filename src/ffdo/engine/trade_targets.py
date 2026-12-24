"""Ranks specific players on another team worth trading for, paired with a
value-matched offer package from your own roster -- the piece Phase 1
(engine/roster_needs.py) deliberately deferred: naming players, not just
positions. See docs/superpowers/specs/2026-09-14-trade-targets-design.md.

`already_selected_yours`/`already_selected_theirs` (player ids already
checked in an in-progress Trade Machine session) are folded into each
team's roster BEFORE target/offer positions are chosen -- your_hypo and
their_hypo below -- the same substitution pattern
roster_needs.position_needs already uses for its before/after preview.
Critically, each side's needs are still scored against every OTHER team's
REAL, frozen state (position_needs only ever substitutes the one entry
being scored into `all_rosters`): computing your needs does not see
their_hypo, and computing their needs does not see your_hypo. This matches
Phase 1's established invariant -- see roster_needs.position_needs's
docstring -- so a hypothetical change on one side never leaks into the
other side's own rank via a side channel.

In a dynasty league, `suggest` also takes the market's prices. It then checks
those suggestions against them and adds one-for-one swaps for players we value
more than the market does. See
docs/superpowers/specs/2026-12-24-dynasty-trade-targets-design.md.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from ffdo.domain.constants import INJURY_OUT_STATUSES
from ffdo.domain.models import DraftPickAsset, RosterEntry, ValuedPlayer
from ffdo.engine import power_ranking, roster_needs
from ffdo.engine import pick_value
from ffdo.engine.dynasty_market import MAX_OVERPAY, DynastyMarket, overpay
from ffdo.engine.trade_value import evaluate_trade, player_value

_POSITIONS = ("QB", "RB", "WR", "TE")
_NEEDY = ("Moderate", "Severe")
_FAIR_MAGNITUDE = 20.0  # same "Fair trade"/"Slight edge" bound as the Trade Machine scoreboard (season.js's tbScoreboardHTML)
_MAX_OFFER_PLAYERS = 2

# Market swaps, all as tested in scripts/research/dynasty_sim.py.
_KEEP_AT_LEAST = {"QB": 2, "RB": 3, "WR": 4, "TE": 1}
_LAST_TRADEABLE_RANK = 250  # nobody trades for the end of a bench
_MAX_OFFERS_PER_PLAYER = 2  # ours: one mispriced player shouldn't fill the list


@dataclass(frozen=True, slots=True)
class TradeSuggestion:
    partner_roster_id: int
    partner_team_name: str
    target_player_ids: tuple[str, ...]
    offer_player_ids: tuple[str, ...]
    offer_picks: tuple[DraftPickAsset, ...]  # empty for redraft/keeper leagues
    target_value: float
    offer_value: float
    net_value_gain: float  # your total roster value: after - before
    differential: float    # target_value - offer_value, for display
    target_position: str
    offer_position: str
    is_market_swap: bool = False


def _players_at_position(entry: RosterEntry, valued: Mapping[str, ValuedPlayer], position: str) -> list[str]:
    return [pid for pid in entry.player_ids if pid in valued and valued[pid].profile.position == position]


def _best_at_position(entry: RosterEntry, valued: Mapping[str, ValuedPlayer], position: str) -> str | None:
    candidates = _players_at_position(entry, valued, position)
    if not candidates:
        return None
    return max(candidates, key=lambda pid: valued[pid].vor)


def _candidates_excluding(entry: RosterEntry, valued: Mapping[str, ValuedPlayer], position: str, excluded: frozenset[str]) -> list[str]:
    return [pid for pid in _players_at_position(entry, valued, position) if pid not in excluded]


def _best_candidate_excluding(entry: RosterEntry, valued: Mapping[str, ValuedPlayer], position: str, excluded: frozenset[str]) -> str | None:
    candidates = _candidates_excluding(entry, valued, position, excluded)
    if not candidates:
        return None
    return max(candidates, key=lambda pid: valued[pid].vor)


def _build_offer_package(
    candidates: list[str],
    target_value: float,
    valued: Mapping[str, ValuedPlayer],
    your_picks: Sequence[DraftPickAsset],
    pick_curve: Mapping[int, Mapping],
    current_season: int,
    round_size: int,
) -> tuple[tuple[str, ...], tuple[DraftPickAsset, ...], float] | None:
    """Finds the smallest offer whose value is inside the fair band of
    `target_value`: your best player, then him plus a bridging pick
    (dynasty/keeper only), then your best two, then those two plus a pick.
    The bridging pick is the most valuable one that doesn't overshoot the
    target. Only players and picks worth something are offered. Returns None
    if nothing within the 2-player cap closes the gap (spec Step 3)."""
    ranked = sorted((pid for pid in candidates if player_value(valued[pid]) > 0),
                    key=lambda pid: -valued[pid].vor)
    pick_worth = [(pick_value.slot_value(p, pick_curve, current_season=current_season,
                                         round_size=round_size), p) for p in your_picks]

    for count in range(1, min(len(ranked), _MAX_OFFER_PLAYERS) + 1):
        offer_players = tuple(ranked[:count])
        value = sum(player_value(valued[pid]) for pid in offer_players)
        if abs(target_value - value) < _FAIR_MAGNITUDE:
            return offer_players, (), value

        fitting = [wp for wp in pick_worth if 0 < wp[0] <= target_value - value]
        if fitting:
            worth, bridge = max(fitting, key=lambda wp: wp[0])
            if target_value - (value + worth) < _FAIR_MAGNITUDE:
                return offer_players, (bridge,), value + worth

    return None


def _net_value_gain(
    your_roster: RosterEntry,
    target_ids: tuple[str, ...],
    offer_ids: tuple[str, ...],
    offer_picks: Sequence[DraftPickAsset],
    free_agent_ids: Iterable[str],
    valued: Mapping[str, ValuedPlayer],
    league,
    *,
    pick_curve: Mapping[int, Mapping],
    current_season: int,
    round_size: int,
) -> float:
    """Your total roster value after the trade minus before, backfilling a
    freed roster spot (offering more players than you receive) with the
    single best available free agent by raw VOR (spec Step 4) -- one FA
    regardless of how many spots actually opened, per the spec's own
    simplification. Any picks in ``offer_picks`` are valued via
    ``pick_value.slot_value`` and subtracted from the net gain, so a pick
    given away as part of the offer costs you just like a player would.
    Below-replacement players count as zero on both sides of the comparison,
    so unloading one is not a gain."""
    before_value, _ = power_ranking.team_value(
        your_roster, valued, league, position="OVR", scope="full", clip_negative=True)
    after_ids = (set(your_roster.player_ids) - set(offer_ids)) | set(target_ids)
    if len(offer_ids) > len(target_ids):
        valued_fas = [pid for pid in free_agent_ids if pid in valued]
        if valued_fas:
            best_fa = max(valued_fas, key=lambda pid: valued[pid].vor)
            after_ids = after_ids | {best_fa}
    after_roster = replace(your_roster, player_ids=tuple(after_ids))
    after_value, _ = power_ranking.team_value(
        after_roster, valued, league, position="OVR", scope="full", clip_negative=True)
    pick_cost = sum(pick_value.slot_value(p, pick_curve, current_season=current_season,
                                          round_size=round_size) for p in offer_picks)
    return (after_value - before_value) - pick_cost


def _hypothetical_rosters(
    yours: RosterEntry, theirs: RosterEntry,
    selected_yours: frozenset[str], selected_theirs: frozenset[str],
) -> tuple[RosterEntry, RosterEntry]:
    """Both rosters as if the players already picked had changed hands."""
    return (
        replace(yours, player_ids=tuple(
            (set(yours.player_ids) - selected_yours) | selected_theirs)),
        replace(theirs, player_ids=tuple(
            (set(theirs.player_ids) - selected_theirs) | selected_yours)))


def _hurt(entries: Iterable[RosterEntry], valued: Mapping[str, ValuedPlayer]) -> frozenset[str]:
    """Players to leave out when comparing our value with the market's: it
    knows how bad an injury is, and we don't, so every one of them would look
    like a bargain."""
    return frozenset(
        pid for entry in entries for pid in entry.player_ids
        if pid in valued and valued[pid].profile.injury_status in INJURY_OUT_STATUSES)


def _costs_too_much(
    market: DynastyMarket,
    target_ids: Sequence[str],
    offer_ids: Sequence[str],
    offer_picks: Sequence[DraftPickAsset],
    round_size: int,
) -> bool:
    """Also true if the market has no price for part of the trade."""
    received = market.package_rank(target_ids, round_size=round_size)
    paid = market.package_rank(offer_ids, offer_picks, round_size=round_size)
    return received is None or paid is None or overpay(paid, received) > MAX_OVERPAY


def suggest_for_team(
    your_roster: RosterEntry,
    their_roster: RosterEntry,
    all_rosters: list[RosterEntry],
    valued: Mapping[str, ValuedPlayer],
    league,
    free_agent_ids: Iterable[str],
    your_picks: Sequence[DraftPickAsset],
    *,
    pick_curve: Mapping[int, Mapping],
    current_season: int,
    round_size: int,
    already_selected_yours: frozenset[str] = frozenset(),
    already_selected_theirs: frozenset[str] = frozenset(),
    market: DynastyMarket | None = None,
) -> list[TradeSuggestion]:
    """With a `market`, only trades it has a price for and that don't cost far
    more than that price."""
    your_hypo, their_hypo = _hypothetical_rosters(
        your_roster, their_roster, already_selected_yours, already_selected_theirs)

    your_needs = roster_needs.position_needs(your_hypo, all_rosters, valued, league)
    their_needs = roster_needs.position_needs(their_hypo, all_rosters, valued, league)

    excluded = already_selected_yours | already_selected_theirs
    if market is not None:
        excluded |= _hurt((your_roster, their_roster), valued)

    target_positions = [
        pos for pos in _POSITIONS
        if your_needs[pos].severity in _NEEDY and their_needs[pos].severity == "Fine"
        and len(_candidates_excluding(their_hypo, valued, pos, excluded)) >= 2
    ]
    offer_positions = [
        pos for pos in _POSITIONS
        if your_needs[pos].severity == "Fine" and their_needs[pos].severity in _NEEDY
        and len(_candidates_excluding(your_hypo, valued, pos, excluded)) >= 2
    ]
    if not target_positions or not offer_positions:
        return []

    free_agent_id_list = list(free_agent_ids)
    suggestions: list[TradeSuggestion] = []
    for target_position in target_positions:
        target_id = _best_candidate_excluding(their_hypo, valued, target_position, excluded)
        if target_id is None:
            continue
        target_ids = (target_id,)
        target_value = player_value(valued[target_id])

        for offer_position in offer_positions:
            candidates = _candidates_excluding(your_hypo, valued, offer_position, excluded)
            built = _build_offer_package(
                candidates, target_value, valued, your_picks, pick_curve,
                current_season, round_size)
            if built is None:
                continue
            offer_ids, offer_picks, offer_value = built
            if market is not None and _costs_too_much(
                    market, target_ids, offer_ids, offer_picks, round_size):
                continue

            evaluation = evaluate_trade(
                {"player_ids": list(target_ids), "picks": []},
                {"player_ids": list(offer_ids), "picks": list(offer_picks)},
                valued_players=valued, pick_curve=pick_curve,
                current_season=current_season, round_size=round_size)
            if abs(evaluation.differential) >= _FAIR_MAGNITUDE:
                continue

            net_gain = _net_value_gain(
                your_hypo, target_ids, offer_ids, offer_picks, free_agent_id_list, valued, league,
                pick_curve=pick_curve, current_season=current_season, round_size=round_size)
            if net_gain <= 0:
                continue

            suggestions.append(TradeSuggestion(
                partner_roster_id=their_roster.roster_id,
                partner_team_name=their_roster.team_name,
                target_player_ids=target_ids,
                offer_player_ids=offer_ids,
                offer_picks=tuple(offer_picks),
                target_value=round(target_value, 1),
                offer_value=round(offer_value, 1),
                net_value_gain=round(net_gain, 1),
                differential=round(target_value - offer_value, 1),
                target_position=target_position,
                offer_position=offer_position,
            ))
            break  # one suggestion per target -- first offer position that clears both filters

    suggestions.sort(key=lambda s: -s.net_value_gain)
    return suggestions


def _market_swaps(
    yours: RosterEntry,
    theirs: RosterEntry,
    valued: Mapping[str, ValuedPlayer],
    market: DynastyMarket,
    excluded: frozenset[str],
) -> list[TradeSuggestion]:
    """Every one-for-one trade where the partner gets the player the market
    ranks at least as high, and you get the one we value more.

    `excluded` should include anyone hurt, see `_hurt`."""
    def tradeable(entry: RosterEntry) -> list[tuple[str, int]]:
        return [(pid, rank) for pid in entry.player_ids
                if pid in valued and pid not in excluded
                and (rank := market.rank(pid)) is not None]

    def depth(entry: RosterEntry) -> Counter[str]:
        return Counter(valued[pid].profile.position for pid in entry.player_ids if pid in valued)

    your_depth, their_depth = depth(yours), depth(theirs)
    their_players = tradeable(theirs)
    swaps = []
    for offer_id, paid_rank in tradeable(yours):
        if paid_rank > _LAST_TRADEABLE_RANK:
            continue
        offer_value = player_value(valued[offer_id])
        offer_position = valued[offer_id].profile.position
        for target_id, received_rank in their_players:
            target_value = player_value(valued[target_id])
            target_position = valued[target_id].profile.position
            gain = round(target_value - offer_value, 1)
            if gain <= 0 or not 0 <= overpay(paid_rank, received_rank) <= MAX_OVERPAY:
                continue
            if target_position != offer_position and (
                    your_depth[offer_position] <= _KEEP_AT_LEAST[offer_position]
                    or their_depth[target_position] <= _KEEP_AT_LEAST[target_position]):
                continue
            swaps.append(TradeSuggestion(
                partner_roster_id=theirs.roster_id,
                partner_team_name=theirs.team_name,
                target_player_ids=(target_id,),
                offer_player_ids=(offer_id,),
                offer_picks=(),
                target_value=round(target_value, 1),
                offer_value=round(offer_value, 1),
                net_value_gain=gain,
                differential=gain,
                target_position=target_position,
                offer_position=offer_position,
                is_market_swap=True,
            ))
    return swaps


def _varied(suggestions: list[TradeSuggestion]) -> list[TradeSuggestion]:
    """Best first, with each target once and each of your players at most
    `_MAX_OFFERS_PER_PLAYER` times."""
    ranked = sorted(suggestions, key=lambda s: (
        -s.net_value_gain, s.target_player_ids, s.offer_player_ids))
    kept, targeted, offered = [], set(), Counter()
    for s in ranked:
        if (targeted.intersection(s.target_player_ids)
                or any(offered[pid] >= _MAX_OFFERS_PER_PLAYER for pid in s.offer_player_ids)):
            continue
        kept.append(s)
        targeted.update(s.target_player_ids)
        offered.update(s.offer_player_ids)
    return kept


def suggest(
    your_roster: RosterEntry,
    partners: Iterable[RosterEntry],
    all_rosters: list[RosterEntry],
    valued: Mapping[str, ValuedPlayer],
    league,
    free_agent_ids: Iterable[str],
    your_picks: Sequence[DraftPickAsset],
    *,
    pick_curve: Mapping[int, Mapping],
    current_season: int,
    round_size: int,
    already_selected_yours: frozenset[str] = frozenset(),
    already_selected_theirs: frozenset[str] = frozenset(),
    market: DynastyMarket | None = None,
) -> list[TradeSuggestion]:
    """Suggestions across all `partners`, most value gained first. Pass a
    `market` for dynasty leagues only."""
    free_agent_id_list = list(free_agent_ids)
    found: list[TradeSuggestion] = []
    for partner in partners:
        found += suggest_for_team(
            your_roster, partner, all_rosters, valued, league, free_agent_id_list, your_picks,
            pick_curve=pick_curve, current_season=current_season, round_size=round_size,
            already_selected_yours=already_selected_yours,
            already_selected_theirs=already_selected_theirs, market=market)
        if market is not None:
            yours, theirs = _hypothetical_rosters(
                your_roster, partner, already_selected_yours, already_selected_theirs)
            found += _market_swaps(
                yours, theirs, valued, market,
                already_selected_yours | already_selected_theirs | _hurt((yours, theirs), valued))
    if market is not None:
        return _varied(found)
    return sorted(found, key=lambda s: -s.net_value_gain)
