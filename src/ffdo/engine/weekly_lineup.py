"""This week's lineup value and optimal slot assignment.

`weekly_value` scores a player's WEEKLY projection (not the rest-of-season
blend `engine.ros_value` computes) and feeds it into the same
`engine.vor.compute` #2 already reuses unchanged, after EXCLUDING players
who cannot play at all this week (on bye, or a hard-out injury status) --
exclusion, not a zero score. #2's "value 0 now, might recover later"
reasoning for a season-long asset doesn't apply here: a player who cannot
play this Sunday has no scenario in which starting them helps this week,
so they must not be eligible to fill a slot at all, not merely score low
enough to lose the comparison (a thin position with every remaining option
also scoring low could otherwise still "win" a slot by default).

`optimal_slots` and `diff` compare players by PROJECTED POINTS, not VOR.
Value over replacement prices scarcity, which matters when acquiring a
player; once he is on the roster, a lineup scores whatever its starters
score. Ranking FLEX by VOR benched the higher scorer whenever his position
was deeper league-wide, costing about 1.5 points a week in superflex and
close to nothing in one-QB leagues (docs/research/
optimizer-research-report.md, sections 3 and 4).

The walk is the same two-phase one `engine.replacement.greedy_fill_slots`
performs (dedicated slots first, then FLEX), reimplemented here to record
which `league.starting_slots` index each pick fills, for a slot-by-slot
diff against the provider's own positionally-aligned starters array.
`engine.roster.team_lineup` still ranks by VOR, since the power ranking
measures roster value rather than one week's score, so the two can pick
different FLEX starters.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ffdo.domain.constants import INJURY_OUT_STATUSES
from ffdo.domain.models import PlayerProfile, SlotDiff, ValuedPlayer, WeeklyProjection
from ffdo.engine import vor
from ffdo.engine.replacement import FLEX_ELIGIBILITY, rank_by_position
from ffdo.engine.scoring import score_stats


def weekly_value(
    player_ids: Iterable[str],
    league,
    *,
    weekly_points: Mapping[str, WeeklyProjection],
    profiles: Mapping[str, PlayerProfile],
    bye_teams: frozenset[str],
) -> dict[str, ValuedPlayer]:
    value_pts: dict[str, float] = {}
    for pid in player_ids:
        proj = weekly_points.get(pid)
        profile = profiles.get(pid)
        if proj is None or profile is None:
            continue
        if profile.team in bye_teams or profile.injury_status in INJURY_OUT_STATUSES:
            continue
        value_pts[pid] = score_stats(proj.stats, league.scoring_settings)
    return vor.compute(value_pts, profiles, league)


def optimal_slots(
    valued: Mapping[str, ValuedPlayer],
    league,
) -> dict[int, str | None]:
    points = {pid: vp.projected_points for pid, vp in valued.items()}
    positions = {pid: vp.profile.position for pid, vp in valued.items()}
    ranked = rank_by_position(points, positions)
    cursor: dict[str, int] = dict.fromkeys(ranked, 0)

    slots = league.starting_slots
    dedicated = [(i, s) for i, s in enumerate(slots) if s not in FLEX_ELIGIBILITY]
    # Narrowest first, whatever order the league lists them in: a SUPER_FLEX
    # that chose before FLEX could take a WR and leave a QB, whom FLEX
    # can't use, on the bench.
    flex = sorted(((i, s) for i, s in enumerate(slots) if s in FLEX_ELIGIBILITY),
                  key=lambda slot: len(FLEX_ELIGIBILITY[slot[1]]))

    result: dict[int, str | None] = {}
    for i, slot in dedicated:
        pool = ranked.get(slot, [])
        idx = cursor.get(slot, 0)
        if idx < len(pool):
            result[i] = pool[idx][1]
            cursor[slot] = idx + 1
        else:
            result[i] = None

    for i, slot in flex:
        eligible = FLEX_ELIGIBILITY[slot]
        best: tuple[float, str] | None = None
        for pos in eligible:
            pool = ranked.get(pos, [])
            idx = cursor.get(pos, 0)
            if idx < len(pool) and (best is None or pool[idx][0] > best[0]):
                best = pool[idx]
        if best is not None:
            pos = positions[best[1]]
            result[i] = best[1]
            cursor[pos] = cursor.get(pos, 0) + 1
        else:
            result[i] = None

    return result


def diff(
    current_starters: tuple[str | None, ...],
    optimal: Mapping[int, str | None],
    locked_teams: frozenset[str],
    valued: Mapping[str, ValuedPlayer],
    profiles: Mapping[str, PlayerProfile],
    league,
) -> list[SlotDiff]:
    def value_of(pid: str | None) -> float:
        if pid is None:
            return 0.0
        vp = valued.get(pid)
        return vp.projected_points if vp is not None else 0.0

    current_starter_ids = {pid for pid in current_starters if pid is not None}

    rows: list[SlotDiff] = []
    for i, slot_label in enumerate(league.starting_slots):
        current = current_starters[i] if i < len(current_starters) else None
        best = optimal.get(i)

        # Nothing actionable: either literally the same player/slot, or `best`
        # doesn't exist, or `best` isn't actually an improvement over `current`
        # (e.g. current's best RB sits in FLEX while a functionally-equivalent
        # RB sits in the dedicated slot -- swapping them would change nothing
        # or make things worse, so it must not be reported as a "swap"), or
        # `best` is already starting in a DIFFERENT slot of the current
        # lineup -- that's `optimal_slots` relabeling an existing starter,
        # not a bench player available to bring in, so it must not be
        # reported as a swap either (the slot that player vacates will pick
        # up its own bench-sourced suggestion, if any, on a later diff once
        # that vacancy actually exists).
        if (current == best or best is None or value_of(best) <= value_of(current)
                or best in current_starter_ids):
            rows.append(SlotDiff(
                slot_index=i, slot_label=slot_label, status="match",
                current_player_id=current, optimal_player_id=None, delta=0.0))
            continue

        current_profile = profiles.get(current) if current else None
        best_profile = profiles.get(best) if best else None
        current_locked = current_profile is not None and current_profile.team in locked_teams
        empty_and_best_locked = (
            current is None and best_profile is not None
            and best_profile.team in locked_teams)
        status = "missed" if (current_locked or empty_and_best_locked) else "suggested_swap"

        rows.append(SlotDiff(
            slot_index=i, slot_label=slot_label, status=status,
            current_player_id=current, optimal_player_id=best,
            delta=round(value_of(best) - value_of(current), 1)))
    return rows
