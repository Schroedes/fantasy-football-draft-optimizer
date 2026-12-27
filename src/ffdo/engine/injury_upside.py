"""Players worth a roster spot for this week's lineup: free agents who beat a
starter outright, and players who pay off if a questionable player sits.

`engine.waiver_value` ranks pickups by value over the rest of the season,
which misses a backup who only matters if the man ahead of him is out, and
offers him up as the player to drop once you have him. This asks what a player
adds to your best lineup this week: every combination of the questionable
players sitting or playing is weighed by how likely it is, and a player who
sits hands part of his points to his teammates.

Sitting is treated as independent from player to player.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import product
from typing import Final

from ffdo.domain.constants import INJURY_OUT_STATUSES, OFFENSE_POSITIONS
from ffdo.domain.models import PlayerProfile, PracticeReport, ValuedPlayer
from ffdo.engine.waiver_value import position_cap
from ffdo.engine.weekly_lineup import fill_slots

# These tables: scripts/fit_injury_upside.py, seasons 2022 to 2025.

# How often a player who was due to play missed the game, by how he practiced
# last. Quarterbacks are those who had started the week before; few of them
# didn't practice (11) or practiced in full (7). The other positions are too
# alike to tell apart. `None`: listed as questionable, but not how he practiced.
_FINAL_QUESTIONABLE: Final[dict[str, dict[str | None, float]]] = {
    "QB": {"none": 0.73, "limited": 0.46, "full": 0.14, None: 0.47},
    "other": {"none": 0.45, "limited": 0.24, "full": 0.07, None: 0.25},
}
# Before the team has announced a game status, a player on the injury report
# who played the week before.
_NOT_YET_ANNOUNCED: Final[float] = 0.22
# All 92 doubtful players missed; kept just short of certain.
_DOUBTFUL: Final[float] = 0.98

# The part of an absent player's projection that each teammate at his position
# gains, the teammate with the highest projection first.
VACATED_SHARE: Final[dict[str, tuple[float, ...]]] = {
    "QB": (0.78,),
    "RB": (0.33, 0.31),
    "WR": (0.08, 0.14, 0.19, 0.19),
    "TE": (0.28, 0.15),
}

# A pickup must add this much on average. Replayed on 31,130 past team-weeks,
# the ones expected to add less added nothing.
_MIN_EXPECTED = 1.0
_MIN_GAIN = 1.0        # points a bench player adds if someone sits, to be worth keeping
_PER_POSITION = 8      # free agents looked at closely, by the most they could score
_MAX_DOUBTS = 8        # questionable players weighed at once: 2 ** 8 combinations


def sit_chance(profile: PlayerProfile, report: PracticeReport | None = None) -> float | None:
    """The chance that a player listed as questionable or doubtful sits, `None`
    for anyone else. Without a `report` his team hasn't announced anything, or
    nobody could tell us."""
    if profile.position not in OFFENSE_POSITIONS:
        return None
    if profile.injury_status == "Doubtful":
        return _DOUBTFUL
    if profile.injury_status != "Questionable":
        return None
    by_practice = _FINAL_QUESTIONABLE["QB" if profile.position == "QB" else "other"]
    if report is None:
        return _NOT_YET_ANNOUNCED
    if report.game_status in ("Doubtful", "Out"):   # Sleeper may be behind
        return _DOUBTFUL
    if report.game_status == "Questionable":
        return by_practice[report.practice]
    # Missing practice early in the week may be a rest day, but a full one is
    # as good a sign then as later.
    return by_practice["full"] if report.practice == "full" else _NOT_YET_ANNOUNCED


@dataclass(frozen=True, slots=True)
class InjuryUpside:
    player_id: str
    drop_player_id: str | None   # None for an open roster spot, or a player you have
    if_sits_id: str | None       # the questionable player this hinges on, if any
    chance: float                # that he sits; 1.0 if it hinges on nobody
    points: float                # this player's projection if he sits
    gain_if_sits: float          # points added to your best lineup if he sits
    expected_gain: float         # the same over everything that could happen


@dataclass(frozen=True, slots=True)
class FreeBackup:
    """The free backup to a questionable player of yours, who isn't worth adding."""
    player_id: str
    if_sits_id: str
    chance: float
    points: float                # his projection if the starter sits
    gain: float                  # what he adds if only that player sits
    behind_id: str | None        # who takes the open spot instead of him


@dataclass(frozen=True, slots=True)
class WeekUpside:
    adds: tuple[InjuryUpside, ...] = ()    # free agents, best first
    backups: tuple[FreeBackup, ...] = ()
    holds: tuple[InjuryUpside, ...] = ()   # the same for players on your bench
    lineup: frozenset[str] = frozenset()   # your best lineup if everyone plays
    reports: Mapping[str, PracticeReport] = field(default_factory=dict)
    raised: Mapping[str, str] = field(default_factory=dict)   # see after_ruled_out
    lowered: Mapping[str, str] = field(default_factory=dict)  # see weather.after_weather
    checked: int | None = None             # free agents looked at; None if not possible

    @property
    def hold_ids(self) -> frozenset[str]:
        return frozenset(u.player_id for u in self.holds)


def after_ruled_out(
    points: Mapping[str, float],
    last_week: Mapping[str, float],
    profiles: Mapping[str, PlayerProfile],
) -> tuple[dict[str, float], dict[str, str]]:
    """(`points` with the news that a player is out priced in, who was raised
    because of whom).

    The feed drops a player's projection the moment he is ruled out, but can
    take a while to raise his teammates'. Until they have risen by half of what
    they usually gain, that usual gain is used. It only covers the first week a
    player misses: after that, he has no projection from the week before.

    Nobody is raised above what the absent player was projected for: a teammate
    close to that already had part of the job, and would get it twice."""
    raised, because = dict(points), {}
    for out, before in sorted(last_week.items(), key=lambda item: (-item[1], item[0])):
        profile = profiles.get(out)
        if (profile is None or before <= 0 or out in points
                or profile.injury_status not in INJURY_OUT_STATUSES
                or profile.position not in VACATED_SHARE):
            continue
        same_job = [pid for pid in points if pid in profiles
                    and profiles[pid].team == profile.team
                    and profiles[pid].position == profile.position]
        mates = sorted((pid for pid in same_job if pid in last_week),
                       key=lambda pid: (-last_week[pid], pid))
        usual = [(mate, share * before)
                 for mate, share in zip(mates, VACATED_SHARE[profile.position])]
        # Only one quarterback plays, so whoever has risen has the job, even
        # one with no projection last week. At the other positions, counting
        # everyone lost more than it saved in the replay.
        counted = same_job if profile.position == "QB" else [mate for mate, _ in usual]
        risen = sum(max(0.0, points[pid] - last_week.get(pid, 0.0)) for pid in counted)
        if risen >= sum(gain for _, gain in usual) / 2:
            continue
        for mate, gain in usual:
            expected = min(last_week[mate] + gain, before)
            if expected > raised[mate]:
                raised[mate] = expected
                because[mate] = out
    return raised, because


def week_upside(
    free_agent_ids: Iterable[str],
    roster_ids: Sequence[str],
    points: Mapping[str, float],
    valued: Mapping[str, ValuedPlayer],
    profiles: Mapping[str, PlayerProfile],
    current_starters: Sequence[str | None],
    locked_teams: frozenset[str],
    league,
    *,
    reports: Mapping[str, PracticeReport] | None = None,
    top_n: int = 5,
) -> WeekUpside:
    """`points` is this week's projection for everyone in the NFL who can play.
    `roster_ids` are your players outside IR and taxi. `valued` is the
    rest-of-season value, which picks the player to drop."""
    def started(pid: str | None) -> bool:
        return pid in profiles and profiles[pid].team in locked_teams

    points = {pid: pts for pid, pts in points.items() if pid in profiles and not started(pid)}
    slots = league.starting_slots
    starters = [*current_starters[:len(slots)]] + [None] * (len(slots) - len(current_starters))
    open_slots = [slot for slot, pid in zip(slots, starters) if not started(pid)]
    mine = [pid for pid in roster_ids if pid in points]

    chances = {pid: sit_chance(profiles[pid], (reports or {}).get(pid)) for pid in points}
    doubts = {pid: chance for pid, chance in chances.items() if chance is not None}

    # backup -> {questionable teammate: points gained if he sits}
    boosts: dict[str, dict[str, float]] = defaultdict(dict)
    groups: dict[tuple[str | None, str], list[str]] = defaultdict(list)
    for pid in sorted(points, key=lambda pid: (-points[pid], pid)):
        groups[profiles[pid].team, profiles[pid].position].append(pid)
    for pid in doubts:
        position = profiles[pid].position
        mates = [m for m in groups[profiles[pid].team, position] if m != pid]
        for mate, share in zip(mates, VACATED_SHARE[position]):
            boosts[mate][pid] = share * points[pid]

    def lineup(ids: Iterable[str], out: frozenset[str]) -> tuple[float, set[str]]:
        now = {pid: points[pid] + sum(b for lead, b in boosts.get(pid, {}).items() if lead in out)
               for pid in ids if pid not in out}
        filled = fill_slots(now, {pid: profiles[pid].position for pid in now}, open_slots)
        used = {pid for pid in filled.values() if pid is not None}
        return sum(now[pid] for pid in used), used

    def outcomes(own: Iterable[str] = ()) -> list[tuple[float, frozenset[str]]]:
        """(chance, who sits) for each combination of the doubts that touch
        your roster, or `own`, the ones behind the player being weighed.
        Past the limit, `own` go first and then those with most at stake."""
        own = set(own)
        named = sorted(own | my_doubts, key=lambda pid: (
            pid not in own, -doubts[pid] * points[pid], pid))[:_MAX_DOUBTS]
        found = []
        for sits in product((False, True), repeat=len(named)):
            chance = 1.0
            for pid, out in zip(named, sits):
                chance *= doubts[pid] if out else 1.0 - doubts[pid]
            found.append((chance, frozenset(p for p, out in zip(named, sits) if out)))
        return found

    # A teammate who sits matters to your players even if he isn't yours.
    my_doubts = {pid for pid in mine if pid in doubts}.union(
        *(boosts.get(pid, {}) for pid in mine))
    if_all_play = lineup(mine, frozenset())[1]

    def quarterbacks(ids: set[str]) -> int:
        return sum(profiles[pid].position == "QB" for pid in ids)

    def gain_from(pid: str, before: list[str], after: list[str], out: frozenset[str]) -> float:
        was, used_before = lineup(before, out)
        now, used_after = lineup(after, out)
        # A quarterback only counts when you'd have been short of one. Those
        # who projected higher than the one they replaced added nothing in the
        # replay (3.1 points expected, 0.1 gained).
        if profiles[pid].position == "QB" and (
                quarterbacks(used_after) <= quarterbacks(used_before)):
            return 0.0
        return now - was

    def upside(pid: str, before: list[str], after: list[str],
               drop_id: str | None = None) -> InjuryUpside | None:
        """What having `pid` is worth, pinned on the questionable player it
        depends on most, or on nobody if he starts as things stand. `None`
        if he isn't worth a spot."""
        own = set(boosts.get(pid, {})) | ({pid} & set(doubts))
        gains = [(chance, out, gain_from(pid, before, after, out))
                 for chance, out in outcomes(own)]
        expected = sum(c * gain for c, _, gain in gains)
        as_is = next(gain for _, out, gain in gains if not out)
        if as_is >= _MIN_GAIN:
            return InjuryUpside(player_id=pid, drop_player_id=drop_id, if_sits_id=None,
                                chance=1.0, points=points[pid], gain_if_sits=as_is,
                                expected_gain=expected)
        best: InjuryUpside | None = None
        best_swing = 1e-9
        for lead in sorted((my_doubts | own) - {pid}):
            p_sits = sum(chance for chance, out, _ in gains if lead in out)
            if not p_sits:
                continue   # past the cut-off in `outcomes`
            if_sits = sum(c * gain for c, out, gain in gains if lead in out) / p_sits
            if_plays = sum(c * gain for c, out, gain in gains if lead not in out) / (1.0 - p_sits)
            swing = p_sits * (if_sits - if_plays)
            if if_sits >= _MIN_GAIN and swing > best_swing:
                best_swing = swing
                best = InjuryUpside(
                    player_id=pid, drop_player_id=drop_id, if_sits_id=lead, chance=p_sits,
                    points=points[pid] + boosts.get(pid, {}).get(lead, 0.0),
                    gain_if_sits=if_sits, expected_gain=expected)
        return best

    def ranked(found: Iterable[InjuryUpside | None]) -> list[InjuryUpside]:
        return sorted((u for u in found if u is not None),
                      key=lambda u: (-u.expected_gain, u.player_id))

    holds = ranked(upside(pid, [p for p in mine if p != pid], mine)
                   for pid in mine if pid not in if_all_play)

    needed = set().union(*(lineup(mine, out)[1] for _, out in outcomes()))
    needed.update(u.player_id for u in holds)
    spots = sum(1 for slot in league.roster_positions if slot not in ("IR", "TAXI"))
    # Someone ruled out for one game has no value today but may be back next week.
    spare = sorted(
        (pid for pid in roster_ids
         if pid in valued and pid not in needed and not started(pid)
         and pid not in current_starters
         and profiles[pid].injury_status not in ("Out", "Sus")),
        key=lambda pid: (valued[pid].vor, pid))

    def to_drop(fa_id: str) -> tuple[bool, str | None]:
        """(whether he fits, who makes room)."""
        position = profiles[fa_id].position
        cap = position_cap(position, league)
        same = [pid for pid in roster_ids if pid in profiles and profiles[pid].position == position]
        at_cap = cap is not None and len(same) >= cap
        if not at_cap and len(roster_ids) < spots:
            return True, None
        if position not in OFFENSE_POSITIONS and same:
            # Nobody keeps two kickers or defenses, so he replaces yours.
            swap = [pid for pid in same if pid in valued and not started(pid)]
            return bool(swap), min(swap, key=lambda pid: valued[pid].vor) if swap else None
        options = [pid for pid in spare if pid not in boosts.get(fa_id, {})
                   and (not at_cap or pid in same)]
        return bool(options), options[0] if options else None

    def season_value(pid: str) -> float:
        return max(0.0, valued[pid].vor) if pid in valued else 0.0

    candidates: dict[str, list[str]] = defaultdict(list)
    for pid in free_agent_ids:
        if points.get(pid, 0.0) > 0:
            candidates[profiles[pid].position].append(pid)

    found: list[InjuryUpside] = []
    for ids in candidates.values():
        ids.sort(key=lambda pid: (-points[pid] - sum(boosts.get(pid, {}).values()), pid))
        starts_now: InjuryUpside | None = None
        for fa_id in ids[:_PER_POSITION]:
            fits, drop_id = to_drop(fa_id)
            if not fits:
                continue
            worth = upside(
                fa_id, mine, [pid for pid in mine if pid != drop_id] + [fa_id], drop_id)
            if worth is None or worth.expected_gain < _MIN_EXPECTED:
                continue
            # Both are in points. Giving up more over the rest of the season
            # than he brings on average this week is a bad trade.
            if drop_id is not None and (
                    season_value(drop_id) - season_value(fa_id) >= worth.expected_gain):
                continue
            if worth.if_sits_id is not None:
                found.append(worth)
            # One is enough: the next best would only start instead of him.
            elif starts_now is None or worth.expected_gain > starts_now.expected_gain:
                starts_now = worth
        if starts_now is not None:
            found.append(starts_now)
    adds = tuple(ranked(found)[:top_n])

    free = {pid for ids in candidates.values() for pid in ids}
    added = {u.player_id for u in adds}
    backups = []
    for lead in sorted(set(mine) & set(doubts), key=lambda pid: (-points[pid], pid)):
        # A receiver has no single backup: his points spread over several.
        if profiles[lead].position == "WR":
            continue
        mate = next((m for m in groups[profiles[lead].team, profiles[lead].position]
                     if m != lead), None)
        if mate not in free or mate in added:
            continue
        out = frozenset({lead})
        without, instead = lineup(mine, out)
        total, used = lineup([*mine, mate], out)
        # Behind your own bench he only matters if he'd play.
        if lead not in if_all_play and total - without < _MIN_GAIN:
            continue
        stand_ins = instead - if_all_play
        backups.append(FreeBackup(
            player_id=mate, if_sits_id=lead, chance=doubts[lead],
            points=points[mate] + boosts[mate][lead], gain=total - without,
            behind_id=(min(stand_ins, key=lambda pid: (points[pid], pid))
                       if mate not in used and stand_ins else None)))
    return WeekUpside(adds=adds, backups=tuple(backups), holds=tuple(holds),
                      lineup=frozenset(if_all_play), reports=reports or {}, checked=len(free))
