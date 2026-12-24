"""Season-to-date actual points per player, from an already-fetched mRoster
payload -- no extra HTTP call.

Each rostered player has a `stats` list. `statSourceId` 0 marks actual points
(1 is a projection), `seasonId` the season (last year's rows can be there too)
and `scoringPeriodId` the NFL week, with 0 for the season's total so far.

There is no row for every week: ESPN sends the total, the week in progress and
the week before it, and no row for a week the player had a bye. For example,
during week 10 of 2019, as (seasonId, scoringPeriodId, appliedTotal):
(2019, 10, 30.0), (2019, 9, 15.0), (2019, 0, 285.0). So points through an
earlier week are the total minus the weeks after it, not a sum of weeks."""

from __future__ import annotations

from ffdo.ingest.espn.crosswalk import Crosswalk


def points_so_far(
    mroster_raw: dict, crosswalk: Crosswalk, season: int, through_week: int,
) -> dict[str, float]:
    """Points through `through_week`, which must be this week or the last one.
    A player without a season total is left out."""
    if through_week < 1:
        return {}
    points: dict[str, float] = {}
    for team in mroster_raw.get("teams") or []:
        for entry in ((team.get("roster") or {}).get("entries") or []):
            sleeper_id = crosswalk.espn_to_sleeper.get(str(entry.get("playerId")))
            if sleeper_id is None:
                continue
            stats = (((entry.get("playerPoolEntry") or {}).get("player") or {}).get("stats") or [])
            total, later = None, 0.0
            for s in stats:
                if s.get("statSourceId") != 0 or int(s.get("seasonId") or 0) != season:
                    continue
                period = int(s.get("scoringPeriodId") or 0)
                applied = float(s.get("appliedTotal") or 0.0)
                if period == 0:
                    total = applied
                elif period > through_week:
                    later += applied
            if total is not None:
                points[sleeper_id] = total - later
    return points
