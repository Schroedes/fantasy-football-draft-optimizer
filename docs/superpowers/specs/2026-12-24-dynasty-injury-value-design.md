# Dynasty values for injured players: design

Noah asked for this on 2026-12-24: injured players have value in future seasons. The rules below are Claude's choices and easy to change.

## The problem

In dynasty, a player who was out, suspended or on injured reserve was worth nothing, on every screen. The Waivers tab told Noah to drop Lamar Jackson (on injured reserve, 25th in the dynasty market) for ten different free agents. A player's level also fell for every game he had missed, as if he had played and scored nothing.

## The rules (dynasty only)

1. **Out, suspended or PUP:** no change in value. It is usually a few games out of a five-year outlook.
2. **Injured reserve:** he loses the rest of this season and keeps every later one.
3. **Missed games don't lower his level.** His pace covers the weeks he could play. The fewer games he has played, the closer he stays to his preseason projection.
4. Rule 3 applies to anyone hurt now, and to healthy running backs, receivers and tight ends who have a team and have played this season. For a healthy quarterback missed games still count against him, because Sleeper's stats can't tell an injured starter from a benched one. The same goes for players who were cut or have never played.

Redraft and keeper values don't change. A dynasty player who has missed no games is valued by the same formula as before, but his value over replacement can move, because more players at his position now count.

Games missed are his team's games minus his own. The team's come from its defense's line in the weekly stats Sleeper already sends. If those stats can't be fetched, missed games count as before.

## Limits

- The app doesn't know how bad an injury is: a torn Achilles and a sprained ankle on injured reserve cost the same. So trade suggestions that compare our value with the market's still leave injured players out.
- A quarterback back from a long injury drops in value until the next preseason projections.
- Power rankings in dynasty measure the value of a roster, so they now count injured players too.
