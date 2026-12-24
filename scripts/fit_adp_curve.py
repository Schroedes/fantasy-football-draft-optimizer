#!/usr/bin/env python
"""Fits ADP_STAT_CURVE: the season stats a player drafted at a given rank at
his position has gone on to produce. Prints a Python literal to review and
paste into domain/constants.py by hand, like fit_age_curve.py.

For each position and stat it fits `a - b * ln(rank + 1.5)`, the shape
scripts/research/tables.py uses. Fitting stats instead of points lets one
table serve any league's scoring: scoring is a weighted sum of stats, so the
result is the same line. Injured players' missed games count as zeros.

Usage: uv run python scripts/fit_adp_curve.py <snapshot-dir>
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from ffdo.domain.constants import OFFENSE_POSITIONS
from ffdo.ingest import players as players_mod
from ffdo.ingest import projections as proj_mod
from ffdo.ingest import snapshot
from ffdo.ingest import stats as stats_mod
from ffdo.ingest.espn.weekly_projections import STAT_KEYS

# Seasons with both preseason ADP and final stats in the snapshot. The
# snapshot's projected points are contaminated for these; ADP is not.
SEASONS = (2022, 2023, 2024, 2025)
# Later "picks" are players nearly nobody drafts. There are hundreds, mostly
# with no stats at all, and they would bend the line for everyone else.
LAST_ADP = 200
STATS = (*STAT_KEYS.values(), "fum", "bonus_rec_te")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot_dir", type=Path)
    snapshot_dir = parser.parse_args().snapshot_dir

    profiles = players_mod.parse(snapshot.load("players_nfl", snapshot_dir))
    rows: dict[str, list[tuple[int, dict]]] = {pos: [] for pos in sorted(OFFENSE_POSITIONS)}
    for season in SEASONS:
        _proj, adp = proj_mod.parse(
            snapshot.load(f"projections_{season}_CONTAMINATED", snapshot_dir), season,
            allow_contaminated=True)
        final = stats_mod.parse(snapshot.load(f"stats_{season}", snapshot_dir), season)
        for pos, out in rows.items():
            drafted = sorted(
                (market.adp["half_ppr"], pid) for pid, market in adp.items()
                if market.adp.get("half_ppr", 999) < LAST_ADP
                and pid in profiles and profiles[pid].position == pos)
            out += [(rank, final[pid].stats if pid in final else {})
                    for rank, (_adp, pid) in enumerate(drafted, start=1)]

    print(f"# Fit from {snapshot_dir.name}, seasons {list(SEASONS)}")
    print("ADP_STAT_CURVE: Final[dict[str, dict[str, tuple[float, float]]]] = {")
    for pos, players in rows.items():
        x = np.log([rank + 1.5 for rank, _stats in players])
        print(f'    "{pos}": {{  # {len(players)} players')
        for key in STATS:
            y = np.array([stats.get(key, 0.0) for _rank, stats in players])
            if not y.any():
                continue
            slope, intercept = np.polyfit(x, y, 1)
            print(f'        "{key}": ({intercept:.3f}, {-slope:.3f}),')
        print("    },")
    print("}")


if __name__ == "__main__":
    main()
