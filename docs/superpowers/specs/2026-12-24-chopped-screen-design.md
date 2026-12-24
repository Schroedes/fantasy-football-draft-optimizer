# Chopped screen (package I): design

Written 2026-12-24. Noah asked for this package to be built through to a pull request; the choices below are the builder's and are open to change in review.

## Why

In a Chopped league the lowest score each week is cut, and the cut team's players go to waivers. Two things in the research are worth showing:

- **Projections flag who is in danger.** The cut team had one of the two lowest projections 45% of the time, against 23% by chance.
- **Hoarding FAAB goes with losing.** In 169 real seasons, teams that had spent least by week 4 won 18%, the others about 23%. That may not be cause and effect.

## Goals

1. Each surviving team's chance of being cut this week. The chances add up to 100%.
2. A warning when you're hoarding FAAB, with the evidence and its limit.

## Non-goals

- No bid advice. The Waivers tab already does that.
- No chance of winning the whole league, and no advice to pick safer or riskier starters. Neither was tested for Chopped.
- Sleeper only. ESPN has no Chopped format in the app.
- No home-screen card.

## What you see

A **Chopped** tab on the season screen, only in Sleeper Chopped leagues (league type 3):

- Your risk, where it ranks, and what an even share would be.
- The FAAB warning, if it applies.
- Every surviving team, most at risk first: risk, projected score, FAAB left.
- The teams already cut.

If you've been cut, the table stays and the headline says so.

## How the risk works

**Each team's expected score** is its best lineup from this week's projections, the same average of Sleeper and ESPN the Lineup tab uses. Rivals are assumed to set a good lineup, because that is how the research measured it. IR, bye and ruled-out players don't count.

As games are played:

| Player's game | Expected points | Uncertainty |
|---|---|---|
| Not started | Projection | Full |
| In progress | The higher of points so far and projection | Full |
| Finished | Points scored | None |

A starter whose game has begun is locked in. A bench player whose game has begun can't be used.

**Uncertainty** comes from how far real scores landed from expectations over 2021–25 (`scripts/fit_score_spread.py`), added up over each lineup. Kickers and defenses use a flat assumed 5 points.

**The chance of being cut** is the chance that a team's score is below every other team's. It is computed exactly on a grid instead of by simulation, so it doesn't jump between refreshes. When all scores are final the lowest team gets 100%. Sleeper breaks a tie by season points, and so does this.

Shown as whole percentages, rounded so they still add up to 100.

## How the FAAB warning works

From week 4 on, with at least four teams left, it shows if you're among the third of surviving teams that have spent the least. Teams level with you count as having spent less, so nobody is warned when everyone has spent the same.

## Approaches considered

| Option | Trade-off |
|---|---|
| **Exact calculation (picked)** | Same answer every time, fast, always adds up |
| Simulating each week, as in the research | Simpler, but numbers wobble on refresh and small risks need many runs |
| Ranking teams by projection only | No idea how close it is |

| Option | Trade-off |
|---|---|
| **A tab on the season screen (picked)** | Beside Lineup and Waivers, where you act on it |
| A separate page | Needs its own navigation for one league |

## Known limits

- **Real danger is a little more extreme than shown.** In the research, teams given a 33% risk were cut 41% of the time.
- Teammates' scores move together a little. Adding players up gives a spread of 19.5 points where real lineups had 20.4.
- A team counts as cut once Sleeper has emptied its roster. Between the last game and that moment, last week's loser still appears.
- One team is cut each week, as Sleeper's rules say.
- FAAB left is the budget minus winning bids, as on the Waivers tab. FAAB moved in trades isn't counted.

## Checked against the 2026 league

Replaying the 12 weeks of the real 2026 Chopped league (13 teams):

- With final scores in, it named the team Sleeper cut in all 12 weeks.
- Before kickoff, the team that was cut had the highest risk in 6 of 12 weeks. Its log score was 1.67, against 1.88 for giving every team the same chance (lower is better). One season is too short to prove much.

## Files

`engine/chopped.py` (new), `web/chopped/` (new), one route in `api/app.py`, one tab in `web/season/season.js`, and `scripts/fit_score_spread.py` (new).
