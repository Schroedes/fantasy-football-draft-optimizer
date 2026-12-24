"""Chopped (guillotine) leagues: the lowest score each week is cut.

`team_outlook` turns a roster into an expected score and how uncertain it is,
`cut_risks` turns those into each team's chance of having the lowest score,
and `hoards_faab` says whether a team is sitting on its waiver money. Why, and
what the research found: docs/superpowers/specs/2026-12-24-chopped-screen-design.md.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from scipy.special import ndtr

from ffdo.domain.constants import INJURY_OUT_STATUSES
from ffdo.domain.models import PlayerProfile, RosterEntry, ValuedPlayer
from ffdo.engine.weekly_lineup import optimal_slots

# Sleeper's `settings.type` for a Chopped league.
SLEEPER_LEAGUE_TYPE: Final = 3

# How far a player's score lands from his projection, as (base, share of the
# projection). Fitted on 2021-25 by scripts/fit_score_spread.py.
SCORE_SPREAD: Final[Mapping[str, tuple[float, float]]] = {
    "QB": (6.9, 0.06),
    "RB": (3.4, 0.35),
    "WR": (3.0, 0.37),
    "TE": (3.0, 0.36),
}
# Kickers and defenses: assumed, not fitted.
OTHER_SPREAD: Final = (5.0, 0.0)

# The evidence on hoarding is about spending by week 4.
HOARDING_FROM_WEEK: Final = 4
HOARDING_MIN_TEAMS: Final = 4

# Lifts players whose game has begun above any projection, so the lineup is
# built around them.
_LOCKED_IN = 1000.0


@dataclass(frozen=True, slots=True)
class TeamOutlook:
    roster_id: int
    expected: float
    spread: float          # standard deviation; 0.0 once every starter is done
    points_for: float      # season points, Sleeper's tiebreak


def survivors(rosters: Iterable[RosterEntry]) -> list[RosterEntry]:
    """The teams still in: Sleeper empties a cut team's roster."""
    return [r for r in rosters if r.player_ids]


def team_outlook(
    roster: RosterEntry,
    league,
    *,
    projected: Mapping[str, float],
    live_points: Mapping[str, float],
    profiles: Mapping[str, PlayerProfile],
    started_teams: frozenset[str],
    finished_teams: frozenset[str],
    bye_teams: frozenset[str],
) -> TeamOutlook:
    """The best score this team can still expect this week.

    Starters whose game has begun are kept. The other slots go to the best
    projections among players who haven't started, benched or not: rivals are
    assumed to set a good lineup by kickoff.
    """
    starters = set(roster.starter_ids)
    unavailable = {*roster.reserve_ids, *roster.taxi_ids}
    locked: list[str] = []
    pool: dict[str, ValuedPlayer] = {}
    for pid in {*roster.player_ids, *starters}:
        profile = profiles.get(pid)
        if profile is None:
            if pid in starters and pid in live_points:
                locked.append(pid)   # nothing known but his points
            continue
        points = projected.get(pid)
        if profile.team in started_teams:
            if pid not in starters:
                continue
            locked.append(pid)
            points = _LOCKED_IN
        elif (points is None or pid in unavailable or profile.team in bye_teams
              or profile.injury_status in INJURY_OUT_STATUSES):
            continue
        pool[pid] = ValuedPlayer(profile, points, points, 0.0, 0, {})

    chosen = {pid for pid in optimal_slots(pool, league).values() if pid is not None}
    expected = variance = 0.0
    for pid in locked:
        profile = profiles.get(pid)
        scored = live_points.get(pid, 0.0)
        if profile is None or profile.team in finished_teams:
            expected += scored
            continue
        guess = max(scored, projected.get(pid, 0.0))
        expected += guess
        variance += _spread(profile.position, guess) ** 2
    for pid in chosen.difference(locked):
        expected += projected[pid]
        variance += _spread(profiles[pid].position, projected[pid]) ** 2
    return TeamOutlook(roster.roster_id, expected, math.sqrt(variance), roster.points_for)


def _spread(position: str, points: float) -> float:
    base, share = SCORE_SPREAD.get(position, OTHER_SPREAD)
    return base + share * max(points, 0.0)


def cut_risks(teams: Sequence[TeamOutlook]) -> dict[int, float]:
    """Each team's chance of the lowest score this week. They sum to 1.

    Scores are treated as independent and bell-shaped. The chance is computed
    on a fine grid, not simulated, so it is the same on every refresh.
    """
    if not teams:
        return {}
    risks = dict.fromkeys((t.roster_id for t in teams), 0.0)
    playing = [t for t in teams if t.spread > 0]
    done = [t for t in teams if t.spread <= 0]
    # Of the teams that are done only the lowest can still be cut, on a tie
    # the one with fewer season points.
    lowest = min(done, key=lambda t: (t.expected, t.points_for, t.roster_id), default=None)
    if not playing:
        risks[lowest.roster_id] = 1.0
        return risks

    mean = np.array([t.expected for t in playing])
    sd = np.array([t.spread for t in playing])
    low, high = (mean - 8 * sd).min(), (mean + 8 * sd).min()
    if lowest is not None:
        # A team still playing is cut only if it ends below this score.
        high = min(high, lowest.expected)
        risks[lowest.roster_id] = float(ndtr((mean - lowest.expected) / sd).prod())
    if high > low:
        steps = min(20_000, max(400, math.ceil(20 * (high - low) / sd.min())))
        edges = np.linspace(low, high, steps + 1)
        below = ndtr((edges[:, None] - mean) / sd)
        landed = np.diff(below, axis=0)                      # this team in this step
        middle = (edges[:-1] + edges[1:]) / 2
        above = ndtr((mean - middle[:, None]) / sd)          # the others above it
        for i, team in enumerate(playing):
            others = np.delete(above, i, axis=1).prod(axis=1)
            risks[team.roster_id] = float((landed[:, i] * others).sum())
    total = sum(risks.values())
    return {roster_id: risk / total for roster_id, risk in risks.items()}


def whole_percents(risks: Mapping[int, float]) -> dict[int, int]:
    """Rounded so that they still add up to 100: every share is rounded down,
    then the ones that lost the most get a point back."""
    if not risks:
        return {}
    percents = {k: math.floor(100 * v) for k, v in risks.items()}
    lost_most = sorted(risks, key=lambda k: (percents[k] - 100 * risks[k], k))
    for k in lost_most[:100 - sum(percents.values())]:
        percents[k] += 1
    return percents


def hoards_faab(spent: Mapping[int, float], roster_id: int, week: int) -> bool:
    """Is this team in the third of surviving teams that has spent the least?
    `spent` covers survivors only. Teams level with this one count as having
    spent less, so nobody is singled out when all have spent the same."""
    if (week < HOARDING_FROM_WEEK or len(spent) < HOARDING_MIN_TEAMS
            or roster_id not in spent):
        return False
    rank = sum(1 for s in spent.values() if s <= spent[roster_id])
    return rank <= len(spent) / 3
