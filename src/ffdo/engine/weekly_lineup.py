"""This week's lineup value and optimal slot assignment.

`playable_points` scores a player's WEEKLY projection (not the rest-of-season
blend `engine.ros_value` computes) and `weekly_value` feeds it into the same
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

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from types import SimpleNamespace

from ffdo.domain.constants import INJURY_OUT_STATUSES
from ffdo.domain.models import (
    PlayerProfile, Scratch, SlotDiff, ValuedPlayer, WeeklyProjection,
)
from ffdo.engine import vor
from ffdo.engine.replacement import FLEX_ELIGIBILITY, rank_by_position
from ffdo.engine.scoring import score_stats

# "NA" is Sleeper's mark for a player away from his team. Unlike the others it
# says nothing about the rest of the season, so only the weekly lineup uses it.
# "Unprojected" is this app's own, for a player who has no injury status but
# isn't expected to play today, such as one left on the practice squad.
UNPROJECTED = "Unprojected"
_NOT_PLAYING = INJURY_OUT_STATUSES | {"NA", UNPROJECTED}


def playable_points(
    player_ids: Iterable[str],
    league,
    *,
    weekly_points: Mapping[str, WeeklyProjection],
    profiles: Mapping[str, PlayerProfile],
    bye_teams: frozenset[str],
) -> dict[str, float]:
    """This week's projected points for those of `player_ids` who can play."""
    points: dict[str, float] = {}
    for pid in player_ids:
        proj = weekly_points.get(pid)
        profile = profiles.get(pid)
        if proj is None or profile is None:
            continue
        if profile.team in bye_teams or profile.injury_status in _NOT_PLAYING:
            continue
        points[pid] = score_stats(proj.stats, league.scoring_settings)
    return points


def weekly_value(
    player_ids: Iterable[str],
    league,
    *,
    points: Mapping[str, float],
    profiles: Mapping[str, PlayerProfile],
) -> dict[str, ValuedPlayer]:
    """`points` are `playable_points`: whoever isn't in them can't play."""
    return vor.compute(
        {pid: points[pid] for pid in player_ids if pid in points}, profiles, league)


def optimal_slots(
    valued: Mapping[str, ValuedPlayer],
    league,
) -> dict[int, str | None]:
    return fill_slots(
        {pid: vp.projected_points for pid, vp in valued.items()},
        {pid: vp.profile.position for pid, vp in valued.items()},
        league.starting_slots)


def fill_slots(
    points: Mapping[str, float],
    positions: Mapping[str, str],
    slots: Sequence[str],
) -> dict[int, str | None]:
    """The highest-scoring lineup: slot index -> player, `None` if left empty."""
    ranked = rank_by_position(points, positions)
    cursor: dict[str, int] = dict.fromkeys(ranked, 0)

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
    """One row per starting slot: who to bring in off the bench, and where.

    Only WHO starts in `optimal` matters here, not which slot it lists him
    in: a starter it merely relabels (WR to FLEX) is not a change. Each
    player missing from the current lineup is paired with the one he puts on
    the bench, and starters stay where they are unless he can't fit without
    one moving. `delta` is that pair's difference in projected points. It is
    only gained once the row's `moves` are made too, so never show it
    without them.

    A change that needs a player whose game has started is "missed".
    """
    slots = league.starting_slots
    current = [*current_starters[:len(slots)]]
    current += [None] * (len(slots) - len(current))
    best_ids = {pid for pid in optimal.values() if pid is not None}

    def value_of(pid: str | None) -> float:
        vp = valued.get(pid) if pid is not None else None
        return vp.projected_points if vp is not None else 0.0

    def locked(pid: str | None) -> bool:
        profile = profiles.get(pid) if pid is not None else None
        return profile is not None and profile.team in locked_teams

    def slots_for(pid: str) -> list[int]:
        # Narrowest first, to keep the flexible slots free for whoever
        # can't play anywhere else.
        position = valued[pid].profile.position
        return sorted((i for i, label in enumerate(slots)
                       if position in FLEX_ELIGIBILITY.get(label, {label})),
                      key=lambda i: len(FLEX_ELIGIBILITY.get(slots[i], ())))

    lineup = list(current)
    status_of: dict[str, str] = {}   # player coming in -> row status
    incoming = sorted(best_ids - set(current), key=lambda pid: (-value_of(pid), pid))

    def path_to_bench(pid: str, *, respect_locks: bool) -> list[int] | None:
        """Slots from the one `pid` enters to the one whose player is benched
        (or that was empty); any in between hold starters who each move one
        step along. Benches the lowest projection, then moves the fewest."""
        came_from: dict[int, int | None] = dict.fromkeys(slots_for(pid))
        queue = list(came_from)
        ends: list[int] = []
        for slot in queue:   # grows while walked: breadth-first, so shortest first
            occupant = lineup[slot]
            if respect_locks and locked(occupant):
                continue
            if occupant is None or occupant not in best_ids:
                ends.append(slot)
                continue
            for other in slots_for(occupant):
                if other not in came_from:
                    came_from[other] = slot
                    queue.append(other)
        if not ends:
            return None
        path: list[int] = []
        step: int | None = min(ends, key=lambda slot: value_of(lineup[slot]))
        while step is not None:
            path.append(step)
            step = came_from[step]
        return path[::-1]

    missed: list[str] = []
    for pid in incoming:
        path = None if locked(pid) else path_to_bench(pid, respect_locks=True)
        if path is None or value_of(pid) <= value_of(lineup[path[-1]]):
            missed.append(pid)
            continue
        for to, frm in zip(reversed(path[1:]), reversed(path[:-1])):
            lineup[to] = lineup[frm]
        lineup[path[0]] = pid
        status_of[pid] = "suggested_swap"

    for pid in missed:
        path = path_to_bench(pid, respect_locks=False)
        if path is None:
            continue
        # Nothing can be done about this one, so it is shown against the
        # player who should have sat rather than the slot to fill first.
        slot = path[-1]
        if value_of(pid) > value_of(lineup[slot]):
            lineup[slot] = pid
            status_of[pid] = "missed"

    def follow(slot: int) -> tuple[tuple[tuple[str, int], ...], str | None]:
        """The starters pushed to other slots by this slot's new player, in
        order, and who sits in the end. Read off the finished lineup, because
        a later change can alter an earlier one's pairing."""
        moves: list[tuple[str, int]] = []
        out = current[slot]
        while out is not None and out in lineup:
            slot = lineup.index(out)
            moves.append((out, slot))
            out = current[slot]
        return tuple(moves), out

    rows: list[SlotDiff] = []
    for i, label in enumerate(slots):
        best = lineup[i] if lineup[i] in status_of else None
        if best is None:
            rows.append(SlotDiff(
                slot_index=i, slot_label=label, status="match",
                current_player_id=current[i], optimal_player_id=None, delta=0.0))
            continue
        moves, benched = follow(i)
        rows.append(SlotDiff(
            slot_index=i, slot_label=label, status=status_of[best],
            current_player_id=current[i], optimal_player_id=best,
            delta=round(value_of(best) - value_of(benched), 1),
            moves=moves, benched_player_id=benched))
    return rows


def _has_started(pid: str | None, locked_teams: frozenset[str],
                 profiles: Mapping[str, PlayerProfile]) -> bool:
    profile = profiles.get(pid) if pid is not None else None
    return profile is not None and profile.team in locked_teams


def best_changes(
    current_starters: Sequence[str | None],
    valued: Mapping[str, ValuedPlayer],
    locked_teams: frozenset[str],
    profiles: Mapping[str, PlayerProfile],
    league,
) -> list[SlotDiff]:
    """`diff` against the best lineup that can still be set.

    `valued` is your own roster. The suggestions come from filling only the
    slots whose starter hasn't played yet, with players who haven't either.
    Starting from the best lineup regardless of locks, as `diff` alone would,
    loses the next best bench player whenever the best one has already played.
    What that lineup had and is now out of reach is still shown, as "missed".
    """
    slots = league.starting_slots
    current = [*current_starters[:len(slots)]]
    current += [None] * (len(slots) - len(current))
    hindsight = diff(tuple(current), optimal_slots(valued, league), locked_teams,
                     valued, profiles, league)

    still_open = [i for i, pid in enumerate(current)
                  if not _has_started(pid, locked_teams, profiles)]
    available = {pid: vp for pid, vp in valued.items()
                 if not _has_started(pid, locked_teams, profiles)}
    open_league = SimpleNamespace(starting_slots=tuple(slots[i] for i in still_open))
    possible = {}
    for row in diff(tuple(current[i] for i in still_open),
                    optimal_slots(available, open_league), frozenset(),
                    available, profiles, open_league):
        if row.status == "suggested_swap":
            slot = still_open[row.slot_index]
            possible[slot] = replace(
                row, slot_index=slot,
                moves=tuple((pid, still_open[to]) for pid, to in row.moves))

    coming_in = {row.optimal_player_id for row in possible.values()}
    going_out = {row.benched_player_id for row in possible.values()}
    rows = []
    for i, row in enumerate(hindsight):
        if i in possible:
            rows.append(possible[i])
        elif row.status == "match" or (
                row.status == "missed" and row.optimal_player_id not in coming_in
                and (current[i] is None or current[i] not in going_out)):
            rows.append(row)
        else:
            rows.append(SlotDiff(
                slot_index=i, slot_label=slots[i], status="match",
                current_player_id=current[i], optimal_player_id=None, delta=0.0))
    return rows


def scratches(
    rows: Iterable[SlotDiff],
    current_starters: Sequence[str | None],
    locked_teams: frozenset[str],
    profiles: Mapping[str, PlayerProfile],
) -> list[Scratch]:
    """The starters who are ruled out and can still be replaced, in slot order.

    `rows` are `best_changes`' for the same lineup: whoever puts the starter on
    the bench there is his replacement.
    """
    rows = list(rows)
    swaps = {row.benched_player_id: row for row in rows if row.status == "suggested_swap"}
    found = []
    for row, pid in zip(rows, current_starters):
        profile = profiles.get(pid) if pid is not None else None
        if (profile is None or profile.injury_status not in _NOT_PLAYING
                or _has_started(pid, locked_teams, profiles)):
            continue
        swap = swaps.get(pid)
        found.append(Scratch(
            player_id=pid, slot_label=row.slot_label, status=profile.injury_status,
            replacement_id=swap.optimal_player_id if swap else None,
            moves=swap.moves if swap else ()))
    return found


def suggested_lineup(rows: Iterable[SlotDiff]) -> dict[int, str | None]:
    """The current lineup with `diff`'s suggested changes made, by slot index.

    This is what the lineup ledger saves, so following the advice on screen
    is scored as followed. `optimal_slots` can list the same starters in
    other slots, which nobody was told to do. "missed" changes are left out:
    it was already too late to advise them.
    """
    rows = list(rows)
    lineup = {row.slot_index: row.current_player_id for row in rows}
    for row in rows:
        if row.status == "suggested_swap":
            lineup[row.slot_index] = row.optimal_player_id
            lineup.update({slot: pid for pid, slot in row.moves})
    return lineup
