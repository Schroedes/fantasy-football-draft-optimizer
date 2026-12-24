# Injury upside in waiver targets: design

Written 2026-12-24. Noah asked for it: Zach Charbonnet was questionable with a concussion, so Noah picked up Emanuel Wilson, who starts if Charbonnet sits. The waiver list couldn't see that. The choices below are the builder's and are open to change in review.

## Why

The Waivers tab ranks pickups by value over the rest of the season. A backup behind a questionable starter scores low there, so he wasn't suggested. Worse, once Noah had Wilson, the tab offered him as the player to drop.

## Goals

1. List free agents who pay off this week if a questionable player sits, with how likely that is and what they add to your best lineup.
2. The same for players already on your bench, marked to keep, and never offer those as the drop.
3. List a free agent who beats your starter this week with nobody hurt.
4. If your own starter is questionable and his direct backup is free, show the backup even when he wouldn't make your lineup, and say who would play instead.
5. Say so when free agents were checked and none is worth adding.
6. Redraft and keeper leagues, Sleeper and ESPN.

## Non-goals

- Dynasty. A roster spot there isn't spent on one week.
- Weeks after this one. If the starter stays out, the backup's own projections rise and the season list picks him up.
- A FAAB bid. The bid curve was fitted to season value, not to one week.

## How it works

**How likely he sits**, from nflverse's injury reports for 2022 to 2025. Once the team has listed him as questionable, it goes by how he practiced last. Before that, usually Friday, it is 22% unless he practiced in full. All 92 doubtful players sat. If this week's reports can't be fetched, the 22% is used.

| Listed as questionable | Did not practice | Limited | Full |
|---|---|---|---|
| Backs, receivers, tight ends | 45% (123) | 24% (453) | 7% (96) |
| Quarterbacks who started the week before | 73% (11) | 46% (50) | 14% (7) |

**What the backup gains.** When a back projected for 8 or more misses a game, the next back's projection rises by a third of his, and the one after by almost as much. A quarterback's backup gets 78%. Receivers' points spread thinly. "Next" goes by this week's projections, because Sleeper moves hurt players down its depth charts.

**What it adds to your lineup.** Your best lineup this week with the pickup, minus the best one without him, over every combination of your questionable players and his teammates sitting or playing. A pickup is listed if he adds a point or more when the player he depends on sits. The order is by average gain. The questionable starter doesn't have to be yours. Of the free agents who would start with nobody hurt, only the best at each position is listed. A kicker or defense replaces the one you have.

Goals 3 to 5 were added after Noah asked why Brian Robinson wasn't suggested behind Bijan Robinson: he projected 10.1 if Bijan sat, just under two players on Noah's bench, and nothing on the screen said so. Receivers are left out of goal 4, because their points spread over several teammates.

**Who to drop**: the lowest season value among players your lineup won't need whoever sits, and nobody who is only out for this week. He is given up only if the pickup's average gain this week is more than the season value lost, both in points.

**The season list** no longer drops a player marked to keep. It drops one of this week's starters only for someone at his position.

Games already started count as settled, and injuries are at most five minutes old. If the schedule or projections can't be fetched, the section is left out.

## Changes after the desktop replay (0.1.19)

The rules were replayed on 31,130 past team-weeks in 274 redraft and keeper leagues, 2021 to 2026. The view before the injury news was reconstructed.

| Listed because | Expected to add | Really added |
|---|---|---|
| Any reason, small gain | under 1 | 0.01 ± 0.14 |
| Any reason, medium gain | 1 to 2 | 0.44 ± 0.50 |
| Any reason, large gain | 2 or more (4.0 on average) | 2.6 ± 0.3 |
| Quarterback who starts as things stand | 3.1 | 0.1 ± 2.5 |
| Someone may sit | 1.2 | 0.4 ± 0.2 |

The replay used rosters as they stood at the end of each week. A manager whose player sat had often replaced him by then, so the teams left are mostly those whose player played. The gain for "someone may sit" is therefore a lower limit.

So:

- A pickup must add a point **on average**, not only if the player sits. The minimum stays despite that lower limit: small gains also added nothing where nobody had to sit (-0.4 ± 0.5).
- A quarterback is listed only if you would otherwise be short of one.
- The free backup to any questionable player of yours is still shown when he isn't recommended: always for a starter, and for a bench player if the backup would add a point.
- The tab says when the player it lists is questionable himself.
- A roster with nobody on it gets no adds. In season that is a Chopped team that was cut.

**When a player is ruled out**, the feed drops his projection at once but can be slow to raise his teammates'. Charbonnet was ruled out on 2026-12-24, and Emanuel Wilson's projection only went from 7.0 to 7.4, so the tab offered him as the drop again. Now, until the teammates have risen by half of what they usually gain, the usual gain is used: last week's projection plus the share above. It applies to the first week a player misses.

Replayed on real absences (weeks 2 to 17, 2019 to 2026), this was right on average while the feed was slow (raised to 7.1, really 6.9, feed 5.4). But it also fired for 17% of absences the feed had already priced in, and made those worse, quarterbacks most of all. Since 0.1.23:

- Nobody is raised above what the absent player was projected for the week before.
- For quarterbacks, the rise of every teammate counts, also one who had no projection the week before.

On 33,598 past team-weeks, the two rules together gained 8,960 points over the plain feed when it was slow (8,780 before) and lost 140 when it had caught up (1,180 before). They still raise someone for 14.6% of the absences the feed has caught up with.

A quarterback picked up to fill an empty spot really added 3.1 ± 1.4 points in the replay, where 9.9 was expected. That comes mainly from the end-of-week rosters, not from the rules. Where your own quarterback was already out or on bye, the pickup added 15 to 18 points against about 19 expected. The gap is in the cases where he was only questionable (0.4 against 8.1). Counted without that bias, questionable quarterbacks sat 41% of the time, against the 46% used here.

Since 0.1.20 the Lineup tab, the home screen's lineup and the late-scratch alert (on screen and on the phone) use the same raised projections, in dynasty leagues too, so they all name the same replacement. A player hurt during his game and ruled out for the next one raises nobody. The projected matchup score and the Chopped tab still use the feed as it is.

## Approaches considered

| Option | Trade-off |
|---|---|
| **Own section, in points for this week's lineup (picked)** | Says plainly what you are betting on. A second list on the tab |
| Add the upside to season value | One list, but mixes one week's points with a season's, and hides the reason |
| Flag every backup of a questionable starter | Simple, but lists many who would never start for you |

## Known limits

- It assumes you learn who sits before the lineup spot in question locks. If the questionable player plays Sunday night and the one you would bench played at noon, you have to guess. The feed has no kickoff times.
- The kind of injury isn't used. In keeper leagues neither is a player's value as next year's keeper.
- Before the game status is announced, a missed practice counts for nothing, since it may be a rest day.
- Players are treated as sitting independently of each other.
- A backup nobody projects, most often a quarterback, isn't found.
- The 5-point minimum on the season list is unchanged.

## Files

`engine/injury_upside.py`, `ingest/practice_reports.py`, `scripts/fit_injury_upside.py` (new), `engine/waiver_value.py`, `engine/weekly_lineup.py`, the waiver and home parts of `api/app.py`, `web/season/`.
