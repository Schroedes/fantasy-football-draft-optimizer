# Late-scratch alert (package G): design

Written 2026-12-24. Noah asked for this package to be built through to a pull request, and chose to have alerts pushed to the phone as well. The other choices are the builder's and are open to change in review.

## Why

Setting a lineup on Friday and never checking again costs 1.1 ± 0.1 points a week (research report, section 4). Teams name their inactive players 90 minutes before kickoff, so the news comes when nobody is looking.

The app also couldn't see it. It read injuries from Sleeper's player list, which it keeps for 24 hours, so a player ruled out on Sunday morning still looked fine on Sunday afternoon.

## Goals

1. When one of your starters is ruled out and his game hasn't started, say so and name the best replacement.
2. Show it on the home screen, for every league at once, and on the Lineup tab.
3. Works for Sleeper and ESPN leagues.
4. Push it to the phone through Home Assistant. **Separate pull request**, after this one.

## Non-goals

- No free-agent pickups. If nobody on the bench can fill the slot, the alert says so.
- No alert for Questionable or Doubtful alone. They may still play.
- No safe-or-risky advice. The report lists it under "Don't build".

## How it works

**Fresh injury status.** Sleeper's weekly projections carry each player's current injury status. The app reads it from there at most five minutes old, skipping the ten-minute copy Sleeper's servers hand out, and it overrides the day-old player list for the lineup. If that fetch fails, the last known status is used.

**Ruled out** means Out, IR, PUP, suspended, or "NA", Sleeper's mark for a player away from the team. On 2026-12-24 none of the players marked Out or NA had a projection.

**No projection on game day** (added 2026-12-25). Sleeper doesn't mark everyone who sits. In Houston at Philadelphia on 2026-12-24, a practice squad running back who wasn't called up only lost his projection. ESPN still projected him for 8 points, so the app would have kept starting him. A starter Sleeper no longer projects is now treated like one who is ruled out, with softer words: "has no projection today and may not play". Three things don't count:

- A gap in the feed. If the fetch fails, or fewer than 8 of his teammates are projected, nobody is marked. In week 16 every team had at least 14.
- A bye, or a game on another day. Only players whose team plays that day are marked.
- A game that has started.

**Best replacement.** The best lineup you can still set, by projected points. Players whose game has started are fixed: a starter stays in his slot, and a bench player can't come in. If the replacement only fits when another starter changes slots, the alert lists that move too.

This also fixes the Lineup tab's suggestions. They used to pick the best lineup first and check who was locked afterwards. If your best bench player had already played on Thursday, the tab said "missed" and never offered the next best one.

**The alert goes away** once you bench the player, or his game starts.

**Phone push.** Where Home Assistant runs the app, a thread checks every league every five minutes while a game is still to come that day, from 12:00 UTC on. It covers starters who play that day, puts one league's scratches in one notification, and sends each player once a week. If Home Assistant's answer gets lost, the same notification is tried three times at most, and a repeat replaces the earlier one on the phone. Tapping it opens the league in Sleeper or ESPN, because this app can't set a lineup. With more than one phone it asks which to use instead of guessing, since one may belong to someone else. It doesn't touch the scorecard, which records only advice you opened.

## Approaches considered

| Option | Trade-off |
|---|---|
| **Status from the weekly projections (picked)** | Fresh, one request for all leagues, a feed the app already uses |
| Refetch the player list more often | Sleeper asks for at most one fetch a day |
| ESPN's injury feed | Another source to match to players, for the same news |

| Option | Trade-off |
|---|---|
| **Alert as soon as he is ruled out, until kickoff (picked)** | Needs no kickoff times, and earlier news is useful too |
| Alert only in the last hours | Would hide a Saturday ruling until Sunday |

| Option | Trade-off |
|---|---|
| **Home Assistant's phone app (picked)** | Already runs the app, no account or key |
| Browser notifications | Need HTTPS, which the app doesn't have |
| A push service such as ntfy | Another service, and anyone who guesses the topic can read it |

## Known limits

- One push per player: if the replacement is ruled out later and you hadn't made the change, there is no second push. The app itself always shows the current advice.

- The alert is as fast as Sleeper. In the one game measured, Houston at Philadelphia on 2026-12-24, inactives were due at 23:45 UTC. Sleeper had one of two injured inactives marked by 23:50 and the other by 00:06, over an hour before kickoff. How soon a projection disappears hasn't been measured: that one was already gone at the first look.
- A backup you start on a hunch can set off the "no projection" alert although he plays. In weeks 5 to 15 of 2026, one to six players a week scored 3 or more points without a projection, mostly backup quarterbacks.
- The scorecard still judges you on the first advice of the week, so following an alert isn't counted there.

## Files

`api/scratch_push.py` (new), `engine/weekly_lineup.py`, `ingest/sleeper/weekly_projections.py`, `domain/models.py`, the lineup and home parts of `api/app.py`, the lineup part of `web/season/`, `web/home/`, and `web/scratches/` (new).
