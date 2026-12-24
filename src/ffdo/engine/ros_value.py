"""Per-player value for the season screen -- THE SWAPPABLE SEAM.

redraft/keeper: value = level * weeks left, where level is points per week and
                the average of two estimates (roadmap package E):
                  pace:        preseason projection, shifting toward points
                               per week so far
                  projections: ADP turned into points, shifting toward the
                               latest weekly projections
                This is "simple half-and-half" in scripts/research/exp_ros.py,
                which predicted the rest of the season better than pace alone
                in 8 of 8 seasons. tests/engine/test_ros_value.py holds the two
                to the same numbers.
dynasty:        see engine/dynasty_value.py. It starts from a full season at
                the pace estimate. The research tested the half-and-half only
                for this season's points, so dynasty doesn't use it. An injury
                costs a player the rest of this season at most, and games he
                missed don't lower his pace -- see `_dynasty_full_season`.
In redraft/keeper engine.vor.compute puts it on a value-over-replacement scale
(redraft/keeper also folds in a durability adjustment once promoted --
see engine/adjustments.py -- via vor.compute's existing `adjustments` kwarg).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence

from ffdo.domain.constants import (
    ADP_STAT_CURVE, INJURY_OUT_STATUSES, OFFENSE_POSITIONS,
)
from ffdo.domain.models import (
    GamesSoFar, PlayerProfile, SeasonProjection, SeasonStatLine, ValuedPlayer,
    WeeklyProjection,
)
from ffdo.engine import adjustments, dynasty_value, vor
from ffdo.engine.dynasty_model import USUAL_SHARE
from ffdo.engine.replacement import replacement_levels
from ffdo.engine.scoring import score_stats

# Points above replacement in each later season, from the dynasty model: takes
# how many players start at each position, each player's (points as a multiple
# of a replacement starter's, share of games played), and past seasons.
LaterSeasons = Callable[
    [Mapping[str, int], Mapping[str, tuple[float, float]],
     Mapping[str, Sequence[SeasonStatLine]]],
    Mapping[str, Sequence[float]]]

K = 4  # pace-blend half-life: at weeks_played == K, pace and preseason weigh equally
GAMES = 17  # a season projection covers this many games
LAST_ADP = 260  # a player drafted later than this counts as undrafted

# For a player hurt before the season, who was never projected. In 2026 the
# usual projection was 0.79 (RB) to 0.91 (QB, WR) of the points per game the
# player scored the season before.
LAST_SEASON_SHARE = 0.85
LAST_SEASON_MIN_GAMES = 8


def _blended_full_season(
    preseason: float, banked: float, weeks_played: int, season_weeks: int,
) -> float:
    if weeks_played <= 0:
        return preseason
    pace_full = (banked / weeks_played) * season_weeks
    w = weeks_played / (weeks_played + K)
    return preseason * (1.0 - w) + pace_full * w


def _from_last_season(history: Sequence[SeasonStatLine], league) -> float:
    """A full season's points, judging by the last one, or 0 if he played too
    little of it."""
    for line in history:
        if line.season == league.season - 1 and line.games_played >= LAST_SEASON_MIN_GAMES:
            per_game = score_stats(line.stats, league.scoring_settings) / line.games_played
            return max(0.0, per_game * GAMES * LAST_SEASON_SHARE)
    return 0.0


def _dynasty_full_season(
    preseason: float, banked: float, profile: PlayerProfile, games: GamesSoFar | None,
    weeks_played: int, season_weeks: int, history: Sequence[SeasonStatLine], league,
) -> float:
    """Points in a full healthy season.

    Missed games are left out of the pace if the player is hurt now, or has a
    team and has played this season. Anyone else may simply have lost his job,
    and so may a healthy quarterback, who is only excused the games he was
    ruled out of or left inactive for, which look the same in the stats. A
    player with an excuse and no projection was hurt before the season, so last
    season stands in for it.
    """
    played, missed, ruled_out = games or GamesSoFar(0, 0)
    excused = 0
    hurt = profile.injury_status in INJURY_OUT_STATUSES
    if hurt:
        excused = missed
    elif played and profile.team:
        excused = ruled_out if profile.position == "QB" else missed
    if (hurt or excused) and preseason <= 0:
        preseason = _from_last_season(history, league)
    weeks_counted = max(0, weeks_played - excused)
    return _blended_full_season(preseason, banked, weeks_counted, season_weeks)


def _share_played(points: float, games: GamesSoFar | None, season_left: float) -> float:
    """The share of this season's games he will have played, as far as it can
    be told now. None for someone with no projection and no points, whose games
    nobody counts if he has no team."""
    if points <= 0:
        return 0.0
    if games is None or not games.played + games.missed:
        return USUAL_SHARE
    so_far = games.played / (games.played + games.missed)
    return season_left * USUAL_SHARE + (1.0 - season_left) * so_far


def _dynasty_values(
    full_season: Mapping[str, float], profiles: Mapping[str, PlayerProfile], league,
    *, season_left: float, goal: dynasty_value.Goal,
    history: Mapping[str, Sequence[SeasonStatLine]], games: Mapping[str, GamesSoFar],
    later_seasons: LaterSeasons | None,
) -> dict[str, ValuedPlayer]:
    """Kickers and defenses are worth this season's points above replacement:
    nobody holds them for years, and the research didn't cover them."""
    positions = {pid: profiles[pid].position for pid in full_season}
    levels = replacement_levels(full_season, positions, league)
    later: Mapping[str, Sequence[float]] = {}
    if later_seasons is not None:
        starters = {pos: 1 + sum(points > level for pid, points in full_season.items()
                                 if positions[pid] == pos)
                    for pos, level in levels.items() if pos in OFFENSE_POSITIONS and level > 0}
        later = later_seasons(starters, {
            pid: (points / levels[positions[pid]], _share_played(points, games.get(pid), season_left))
            for pid, points in full_season.items()
            if profiles[pid].active and positions[pid] in starters}, history)
    out = {}
    for pid, points in full_season.items():
        profile = profiles[pid]
        if profile.position not in levels:
            continue  # the league doesn't start this position, as in vor.compute
        level = levels[profile.position]
        if profile.position in OFFENSE_POSITIONS:
            worth = dynasty_value.value(
                dynasty_value.season_outlook(points, profile), level, season_left=season_left,
                out_for_season=profile.injury_status == "IR", goal=goal, later=later.get(pid))
        else:
            worth = points - level
        out[pid] = ValuedPlayer(profile=profile, projected_points=points, adjusted_points=points,
                                vor=worth, tier=0, adjustments={})
    return out


def pace_level(preseason: float, banked: float, weeks_played: int) -> float:
    """Points per week: `preseason` (per week) blended with `banked`, the
    season's points so far."""
    if weeks_played <= 0:
        return preseason
    k = K / (K + weeks_played)
    return k * preseason + (1.0 - k) * banked / weeks_played


def projection_level(preseason: float, weekly: Sequence[float | None]) -> float:
    """Points per week: `preseason` (per week) blended with a running average
    of the weekly projections.

    `weekly` runs from week 1 to the coming week. A 0 means a bye or an injury:
    the player keeps his level, and loses part of it from the second such week
    in a row. `None` means nobody knows (the feed was down), and is skipped.
    """
    last, out = preseason, 0
    for week, points in enumerate(weekly):
        if points is None:
            continue
        if points > 0:
            last = points if out > 0 or week == 0 else 0.5 * last + 0.5 * points
            out = 0
        else:
            out += 1
    k = K / (K + max(0, len(weekly) - 1))
    level = k * preseason * (1.0 if out < 2 else 0.5) + (1.0 - k) * last
    return level * (1.0 if out < 2 else 0.65 if out < 4 else 0.35)


def market_points(
    adp: Mapping[str, float], profiles: Mapping[str, PlayerProfile], league,
) -> dict[str, float]:
    """Season points implied by each player's ADP rank at his position."""
    lines = {
        pos: (score_stats({key: a for key, (a, _b) in curve.items()}, league.scoring_settings),
              score_stats({key: b for key, (_a, b) in curve.items()}, league.scoring_settings))
        for pos, curve in ADP_STAT_CURVE.items()}
    drafted: dict[str, int] = {}
    points = {}
    for pid in sorted(adp, key=lambda pid: (adp[pid], pid)):
        pos = profiles[pid].position if pid in profiles else None
        if pos not in lines or adp[pid] >= LAST_ADP:
            continue
        drafted[pos] = drafted.get(pos, 0) + 1
        a, b = lines[pos]
        points[pid] = max(0.0, a - b * math.log(drafted[pos] + 1.5))
    return points


def roster_value(
    player_ids: Iterable[str],
    league,
    *,
    resolved_format: str,
    season_proj: Mapping[str, SeasonProjection],
    profiles: Mapping[str, PlayerProfile],
    actuals: Mapping[str, float],
    weeks_played: int,
    season_weeks: int = 18,
    history: Mapping[str, Sequence[SeasonStatLine]] | None = None,
    weekly: Sequence[Mapping[str, WeeklyProjection] | None] | None = None,
    adp: Mapping[str, float] | None = None,
    games: Mapping[str, GamesSoFar] | None = None,
    goal: dynasty_value.Goal = "years",
    later_seasons: LaterSeasons | None = None,
) -> dict[str, ValuedPlayer]:
    """`games`, `goal` and `later_seasons` are for dynasty only.
    `weekly` holds the projections for week 1 to the coming week, `None` for
    a week that couldn't be fetched. Without the coming week's, value rests on
    pace alone. `adp` is in the league's format; without it, the preseason
    projection stands in. Neither is used in dynasty, or for kickers and
    defenses, which the research didn't cover."""
    is_dynasty = resolved_format == "dynasty"
    value_pts: dict[str, float] = {}
    use_weekly = bool(weekly) and weekly[-1] is not None and not is_dynasty
    market = market_points(adp, profiles, league) if use_weekly and adp else None
    # At least one, so that players still rank once the season is over.
    weeks_left = max(1, season_weeks - weeks_played)

    for pid in player_ids:
        proj = season_proj.get(pid)
        profile = profiles.get(pid)
        if proj is None or profile is None:
            continue

        preseason = score_stats(proj.stats, league.scoring_settings)
        banked = float(actuals.get(pid, 0.0))

        if not profile.active:
            value_pts[pid] = 0.0
        elif is_dynasty:
            value_pts[pid] = _dynasty_full_season(
                preseason, banked, profile, (games or {}).get(pid), weeks_played, season_weeks,
                (history or {}).get(pid, ()), league)
        elif profile.injury_status in INJURY_OUT_STATUSES:
            value_pts[pid] = 0.0
        else:
            level = pace_level(preseason / GAMES, banked, weeks_played)
            if use_weekly and profile.position in OFFENSE_POSITIONS:
                projected = [
                    None if week is None
                    else score_stats(week[pid].stats, league.scoring_settings)
                    if pid in week else 0.0
                    for week in weekly]
                drafted_as = preseason if market is None else market.get(pid, 0.0)
                level = (level + projection_level(drafted_as / GAMES, projected)) / 2
            value_pts[pid] = max(0.0, level * weeks_left)

    if is_dynasty:
        season_left = max(0.0, 1.0 - weeks_played / season_weeks)
        return _dynasty_values(
            value_pts, profiles, league, season_left=season_left, goal=goal,
            history=history or {}, games=games or {}, later_seasons=later_seasons)

    if adjustments.DURABILITY_WEIGHT:
        positions = {pid: profiles[pid].position for pid in value_pts if pid in profiles}
        season_replacement = replacement_levels(value_pts, positions, league)
        replacement_ppg = {pos: level / season_weeks for pos, level in season_replacement.items()}
        built = adjustments.build(
            profiles, history or {}, value_pts, replacement_ppg,
            durability_weight=adjustments.DURABILITY_WEIGHT,
            current_season=league.season)
        return vor.compute(value_pts, profiles, league, adjustments=built)

    return vor.compute(value_pts, profiles, league)
