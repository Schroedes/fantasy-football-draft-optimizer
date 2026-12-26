# Weather in the lineup projections: design

Written 2026-12-25. Noah asked for it after the Texans at Eagles game, which was played in the rain. The choices below are the builder's and are open to change in review.

## Goal

Lower a player's projection for this week when the forecast says his game will be wet or gusty, by as much as past games show the projections miss, and say so on the page.

## What past games show

1,514 outdoor games from 2018 to week 16 of 2026, with the forecast issued six hours before kickoff. Players who played are compared with the average of their Sleeper and ESPN projections. So this is what the projections **missed**, not the whole effect of the weather, and it isn't counted twice.

| | Full rain (4 mm in three hours) | Full gusts (40 mph, starting at 20) |
|---|---|---|
| QB | -14% ± 7 | -16% ± 8 |
| WR | -14% ± 6 | -18% ± 10 |
| TE | -22% ± 12 | -15% ± 14 |
| QB, WR and TE together | -14% ± 6 | -17% ± 7 |
| RB | -11% ± 7 | +1% ± 9 |
| K | -7% ± 8 | -21% ± 10 |

- Both effects show up in the first and the second half of the seasons.
- With a forecast from 18 to 23 hours before kickoff, the passing game lost 11% ± 7 in rain and 18% ± 7 in gusts. (159 games are missing from that check, most from early seasons.)
- Betting totals miss it too: games with more than 2 mm forecast ended about 5 points under the line.
- Cold and steady wind added nothing clear. Only six games had snow in the forecast.
- Defenses gained about 15%, with a wide margin (± 12 to 16). Not used.

**Does it pick better starters?** Each season was predicted from the others. Where the weather changed which of two players was projected higher, the new choice scored 0.7 ± 0.4 points more on average, in 8 of 9 seasons. The day-before forecast gave 0.6 ± 0.4. So it helps a little, in few weeks.

## How it works

- Rain counts from 0 to 4 mm over the three hours from kickoff, gusts from 20 to 40 mph an hour in. Quarterbacks, receivers and tight ends lose up to 15% for each, backs 10% for rain only, kickers 15% for gusts only.
- Only games within 24 hours that have no roof. Retractable roofs count as closed.
- The place and time come from nflverse's schedule file, the forecast from Open-Meteo's US model, which starts from the same HRRR model the effect was measured on. Refreshed every half hour. Once a game starts, the last forecast before it stays.
- If the forecast or the schedule can't be fetched, the last one is used, or the projections stand as they are.
- The Lineup tab, the home screen's lineup, the late-scratch alert and this week's pickups all use it. A note names the cause for anyone lowered by 3% or more.
- The projected matchup score and the Chopped tab still use the plain projections.

## Known limits

- Open-Meteo's gusts come from the same model but were not compared with NOAA's archive game by game.
- Games in London and Mexico City use the forecast, but weren't part of the measurement.
- A new outdoor stadium must be added to `STADIUMS` in `ingest/weather.py`; until then its games are left alone.

Refit with `uv run --with eccodes python scripts/fit_weather.py`.

## Approaches considered

| Option | Trade-off |
|---|---|
| **Lower the projection by a fitted share (picked)** | Changes the advice only when it matters. Small, capped effect |
| Show the forecast, change nothing | No risk, but leaves Noah to guess how much rain is worth |
| Use betting totals instead | Tested earlier for the research report and not worth it; they also miss the rain |
| Change passing, rushing and catching separately | Fits any scoring, but too few wet games to fit each one |
