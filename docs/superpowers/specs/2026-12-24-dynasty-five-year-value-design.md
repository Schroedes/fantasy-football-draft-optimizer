# Dynasty values for winning now and the next five years: design

Noah asked for this on 2026-12-24: values ranked players as if only this season mattered, and most trade targets gave young players away for old ones. Noah wants to win and keep winning for five years, with a short-term boost still possible. The rules below are Claude's choices and easy to change.

## Why old players came out ahead

1. **Nobody retired.** The age curve was fitted only on players who played in two seasons in a row, so it never saw anyone leave. It had a running back of 33 or older keep 100% of his points for five years. Real ones kept 56, 34, 20, 8 and 0%.
2. **A season that is nearly over counted in full,** and more than any later one.
3. **Seasons were averaged before comparing with a replacement starter.** That hides a young player who starts later, and gives nothing for the chance that a player becomes a starter.

## The rules (dynasty only)

1. **Expected points** for this season and each of the next five, from the share of his points a player keeps at each age (`DYNASTY_POINTS_KEPT`). A player who left the league counts as zero, so the share covers decline, injuries and retirement. `scripts/fit_dynasty_ageing.py` fits it on Sleeper's season stats since 2013.
2. **Each season is compared with a replacement starter on its own.** The outlook is uncertain, more so every year, and a player who disappoints can be benched. So a player just below the line is worth something, and nobody is worth less than zero.
3. **This season counts for what is left of it. Each of the next five counts in full.** Late in a season that ranks players slightly less accurately, and leans younger (see the mid-season test). There is no yearly discount, because Noah wants to keep winning. In the test below, a 15% discount gained 2.5 points more this season and 1.2 fewer in each later one.
4. **Win now** is a switch on the Targets tab. It counts only the next season's worth of games: what is left of this season, and the rest from the next one. Each trade then also shows its long-term change. Every other screen uses rule 3.
5. **Injured reserve** still costs a player the rest of this season only.

Values are scaled to the size they had, because pick values, the fair-trade band and the waiver minimum depend on it. Waivers accept a gain of 1 point in dynasty instead of 5, because values near the end of a bench are now close together.

Kickers and defenses keep this season's value only. Redraft and keeper don't change.

## Tested on past seasons

Start years 2021 to 2025, 12-team superflex, full PPR. Each value was fed what was known before the season, with ageing fitted on earlier seasons only. Between two players at the same dynasty ADP, take the one the value prefers. Points above a replacement starter gained per swap:

| | This season | Later seasons, per season |
|---|---|---|
| Before | +22.1 | +10.6 |
| After | +20.6 | +15.5 |

Later seasons improved in four of the five start years and slipped by 0.8 in 2025. Later start years have fewer later seasons to check, and swaps overlap, so the size is uncertain.

### In the middle of a season

There are no mid-season market prices to test swaps with, so this checks only how well values rank the top 200 players by what they did in later seasons. Start years 2018 to 2025, points so far blended into the projection. Rank correlation after 15 weeks:

| | Later seasons | Next season |
|---|---|---|
| Before | 0.646 | 0.612 |
| Before, with its age curve refitted on the six seasons before each test year | 0.643 | 0.602 |
| **This season counts for what is left of it (used)** | 0.637 | 0.585 |
| The same, but at least half | 0.646 | 0.600 |
| This season always counts in full | 0.650 | 0.608 |

So late in a season this version ranks later seasons slightly worse than the values it replaces, and the next one too. After 5 weeks it is slightly better for later seasons (0.620 against 0.610).

It was chosen anyway because Noah asked for values that lean young and don't trade young players away, and what a player did in a season that is nearly over can't help anymore. Counting this season for at least half was tried. It was more accurate, but in week 16 of 2026 it made 7 of the 10 trade targets in one of Noah's two leagues older than the player given up, against 3 of 10 without it. Noah has not confirmed this choice. To change it, put a minimum on the first weight in `dynasty_value.value`.

## Limits

- **Quarterbacks of 33 and older still come out too high.** In the swap test they lost 4.5 points a later season (11 players). Fitting the age curve on recent seasons only didn't fix it reliably, so it is left to the learned model.
- **Tight ends in leagues that pay them extra per catch.** The test had no such bonus. The market ranks used there do include one, but its size may differ from the league's, so part of the gap between our rank and the market's can come from that.
- **Young backups:** players of 25 or younger do beat this curve on average. A bonus for being next in line hardly moved the test (up to 0.4 points a swap), so there is none. Being behind an *old* starter showed no extra value for running backs (27 players) or receivers (11), and some for quarterbacks (11). The model learned from NFL history has since replaced the ageing table for most players: see 2026-12-24-dynasty-model-design.md.
- The app doesn't know how bad an injury is, so market swaps still leave injured players out.
