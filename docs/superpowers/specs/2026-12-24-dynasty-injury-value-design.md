# Dynasty values for injured players: design

Noah asked for this on 2026-12-24: injured players have value in future seasons. The rules below are Claude's choices and easy to change.

## The problem

In dynasty, a player who was out, suspended or on injured reserve was worth nothing, on every screen. The Waivers tab told Noah to drop Lamar Jackson (on injured reserve, 25th in the dynasty market) for ten different free agents. A player's level also fell for every game he had missed, as if he had played and scored nothing.

## The rules (dynasty only)

1. **Out, suspended or PUP:** no change in value. It is usually a few games out of a five-year outlook.
2. **Injured reserve:** he loses the rest of this season and keeps every later one.
3. **Missed games don't lower his level.** His pace covers the weeks he could play. The fewer games he has played, the closer he stays to his preseason projection.
4. Rule 3 applies to anyone hurt now, and to healthy players who have a team and have played this season. For a healthy quarterback it covers only the games he was ruled out of, because in the others he may have been benched. A quarterback who was left off the game-day roster without being hurt looks the same as one ruled out, so he is excused too. It doesn't apply to players who were cut or have never played.
5. **Hurt before the season, never projected:** last season stands in for the projection, at 85% of its points per game, if he played at least 8 games of it. In 2026 players were usually projected for 79% to 91% of the season before, depending on position.

Redraft and keeper values don't change. A dynasty player who has missed no games is valued by the same formula as before, but his value over replacement can move, because more players at his position now count.

Games missed are his team's games minus his own. The team's come from its defense's line in the weekly stats Sleeper already sends. A player has no line at all for a week he was ruled out, and one that says "active" for a week he spent on the bench or on injured reserve. If those stats can't be fetched, missed games count as before.

## Limits

- The app doesn't know how bad an injury is: a torn Achilles and a sprained ankle on injured reserve cost the same. So trade suggestions that compare our value with the market's still leave injured players out.
- A quarterback back from injured reserve drops in value until the next preseason projections, because those weeks look like weeks on the bench.
- A rookie hurt before his first season has no last season to go by, so he is still worth nothing.
- Power rankings in dynasty measure the value of a roster, so they now count injured players too.

Rule 5 and the quarterback part of rule 4 were added later the same day, after a review on Noah's desktop found both gaps.
