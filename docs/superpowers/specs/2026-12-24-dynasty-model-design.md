# A dynasty model learned from NFL history: design

Noah asked for this on 2026-12-24: turn past players' stats into what they would have scored in our leagues, and learn from that how players age, fade and get replaced. Later the same day Noah added backups taking over, teams signing or trading for someone else, the yearly rookie draft, and high picks who sit for years, like Jordan Love. The rules below are Claude's choices.

## What it does

1. **History.** Every QB, RB, WR and TE season since 1999 (nflverse, CC BY 4.0) is in `src/ffdo/data/`, with age, draft pick and games. A player keeps an empty season for two years after he was drafted or last played, so the model also sees those who never came back.
2. **Your scoring.** Each season is scored with the league's own settings and compared with a replacement starter of that season, counted from the league's lineup. Yardage bonuses per game can't be scored from season totals and are ignored.
3. **Forecast.** For each of the next five seasons, `engine/dynasty_model.py` predicts points above a replacement starter. Hurt, benched and retired seasons count as zero, so those risks are included. Inputs: his level now and in the last two seasons, best season, age, years in the league, draft pick and share of games played.
4. **Value.** `dynasty_value.value` uses the forecast for the later seasons. This season, kickers, defenses and players the model can't place work as before. The scale went from 2.5 to 2.0 so that values keep their size, because pick values and trade limits depend on it.

It is a ridge regression per position and season ahead, fitted in the app in 0.2 seconds with numpy.

## Tests on seasons it hadn't seen

Standing at the end of each season from 2009 to 2024, forecast up to five more (`scripts/backtest_dynasty_model.py`). The ageing table is 0.1.17's, which was fitted on many of these seasons, so this flatters it.

| | Rank agreement, full PPR | Half PPR | Model ahead in |
|---|---|---|---|
| Model | 0.65 | 0.64 | |
| Ageing table (0.1.17) | 0.55 | 0.55 | 16 of 16 seasons |
| This season alone | 0.53 | 0.53 | 15 and 16 of 16 |

In a one-off comparison during design, gradient-boosted trees (0.63) and nearest neighbours (0.64) did no better than the regression (0.66).

**Before a season**, with ESPN's projections as this season's level, start years 2018 to 2024: agreement with later seasons was 0.58, against 0.55 for the ageing table and 0.53 for the values before 0.1.17. Choosing between players at the same dynasty ADP (2021 to 2024), it gained 10.5 points a season later on, against 11.7 for the table and 8.0 before. That second gap is small and rests on four seasons.

**During a season**, with this season's pace blended into the projection and this season counted as the app does, 2018 to 2024. Rank agreement with all later seasons:

| | Preseason | Week 5 | Week 10 | Week 15 |
|---|---|---|---|---|
| Model | 0.59 | 0.64 | 0.68 | 0.69 |
| Ageing table (0.1.17) | 0.55 | 0.59 | 0.64 | 0.66 |
| Before 0.1.17 | 0.52 | 0.56 | 0.61 | 0.63 |

The model beat both in all seven seasons at every point, for the next season as well. Counting this season for at least half made no difference to the model, so it counts only for what is left of it.

**The market is still a little better before a season.** Among its own top 200 (2021 to 2024), Sleeper's dynasty ADP agreed 0.58 with later seasons, the model 0.56 and the ageing table 0.53. Averaging model and market gave 0.59. Four seasons are too few to be sure of gaps that small.

**Against the market today** (RosterAudit's top 200, not used in fitting): 0.88 in GDK and 0.91 in Room Temp IQ, against 0.82 and 0.85 for the ageing table.

**Trade targets.** On 2026-12-24, the ten best suggestions for every team (without draft picks) brought in players 0.7 years younger than those given up in GDK and 2.2 in Room Temp IQ, against 0.1 and 0.5 with the ageing table.

## Who takes over

Teams whose main player at a position was old (QB 34, RB 28, WR 30, TE 31) and wasn't the main player a year later, 1999 to 2024:

| New main player | QB | RB | WR | TE |
|---|---|---|---|---|
| Teammate | 34% | 54% | 65% | 58% |
| From another team | 39% | 25% | 21% | 25% |
| Rookie | 27% | 20% | 15% | 17% |
| Cases | 44 | 118 | 102 | 24 |

The stats don't separate trades from signings.

- **Who moves where can't be predicted from this data.** A ranking of likely movers named the right newcomer first in 6% of openings and in its top ten in 22% (36 openings). So only the general odds are in the model: it learned from what happened to all such players, moves included.
- **Being behind an old starter** didn't improve the forecasts (167 young backups; error 32.7 with it, 32.6 without), so it isn't an input.

## Rookies

Classes of 2018 to 2024, before their first season: agreement with what they went on to do was 0.58, against 0.54 for NFL draft order and 0.53 for the old values. Market ADP did better on the four classes that have it (0.61 against 0.58). An opening on the new team added nothing to draft spot and position (0.540 with it, 0.547 without).

## High picks who sit

27 seasons since 1999, from 19 players, in which a first-round quarterback played less than 35% of the games in one of his first three years without having been good. They averaged 18 points above replacement the next season and 38 by the third. A few stars (Rodgers, Culpepper, Rivers, Love) make up most of that, and about half of the 19 were never worth starting. An extra input for them made forecasts worse on unseen seasons (error 27.4 against 24.4), so there is none.

So the model keeps some value for a high pick who sits, but it can't tell a Love from a Paxton Lynch. After 2020 it gave Love about 10 points above replacement a season; he then scored 0, 0, 125, 27 and 35 in GDK's scoring.

## Keeping it up to date

Run `scripts/build_nfl_history.py <last finished season>` after the NFL draft, so that new rookies have a draft pick, and after the regular season, so that the model learns from it. If nobody does, the last season comes from Sleeper's stats and new rookies count as undrafted.

## Limits

- Forecasts are averages. No player is likely to match his exactly.
- It doesn't know contracts, coaches, depth charts or how bad an injury is.
- **Quarterbacks of 33 and older are right on average, but not in every era.** At season's end in 2018 to 2024 it expected 25 points above replacement a season from them and they gave 17 (60 cases). In 2009 to 2017 it expected 26 and they gave 35 (69 cases). Extra age inputs didn't improve either, so there are none.
- It is a little low on running backs and receivers under 24.
