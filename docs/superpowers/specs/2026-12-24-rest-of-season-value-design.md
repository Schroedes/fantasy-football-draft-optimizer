# Rest-of-season value (roadmap package E)

Written 2026-12-24. Evidence: `docs/research/optimizer-research-report.md`, item 9 and "Waivers and rest-of-season value".

## Why

The app values a player from his preseason projection and his points so far. It never looks at what he is projected to score now, so it is slow to notice a new role or a lost one. Averaging that value with one built from weekly projections predicted the rest of the season better in 8 of 8 seasons. The best free agents it picked scored about 0.3 more points a week.

## The formula

For redraft and keeper leagues, for QB, RB, WR and TE:

    value = (pace level + projection level) / 2 x weeks left

- **Pace level:** the preseason projection per game, shifting toward points per week so far. They weigh the same after four weeks.
- **Projection level:** the points his ADP implies, shifting the same way toward a running average of his weekly projections. A bye changes nothing. A longer absence lowers it in steps.

This is "simple half-and-half" in `scripts/research/exp_ros.py`. A test runs the research code beside the app's and requires the same numbers for every week.

## Decisions

- **Times the weeks left.** The app used to take the full-season estimate and subtract the points so far. That gave too little credit to anyone ahead of his projection and too much to anyone behind it: after four weeks, 2 points for each point per week of difference. The research measured points per week, so value is now that times the weeks left. After the last week it is one week's worth, so players still rank.
- **ADP needs a table.** The research turned ADP into points with a curve fitted on an archive that isn't in the repo. `scripts/fit_adp_curve.py` fits the same shape on the snapshots that are (2022 to 2025). It fits each stat rather than points, so one table serves any league's scoring. The app's numbers therefore differ a little from the research's where ADP counts, most in the first weeks. If the feed has no ADP at all, the preseason projection is used.
- **Dynasty is unchanged.** The research tested this formula on the points left in one season. Dynasty value looks five years ahead, and its trade advice was tested with today's values.
- **Kickers and defenses** use the pace level only. The research left them out.
- **Every week's projections are fetched,** from week 1 to the coming one, six at a time. A finished week is kept once both Sleeper and ESPN have answered for it.
- **Outages:** a past week that can't be fetched is skipped, not counted as an absence. Without the coming week, values use the pace level alone. Either way a warning is logged and the page loads.

## Approaches considered

- **Fetch the past weeks when needed (chosen).** Works from the first page load in any week.
- **Use only the coming week's projection.** One fetch, but it isn't what was tested, and one odd week would swing a value.
- **Read them from the season recorder.** No extra fetches, but only for installs that have been recording since week 1.

## Not in this package

The bid formula, trade suggestions' rules (package H), and any screen changes.

## Done when

The levels match the research code in every week. Every redraft screen uses the new value, and a player is worth the same on all of them. All tests pass, and package E is ticked in `docs/roadmap.md`.
