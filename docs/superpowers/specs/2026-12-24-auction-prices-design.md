# Auction prices from past drafts (package F): design

Noah asked for the roadmap work to be picked up on 2026-12-24 and for a finished pull request with a demo. The points marked **my call** were not discussed first and are easy to change.

## Why

In 27 real auctions from other leagues, pricing players halfway between our value and the room's usual price, and bidding 10% under that, gained about 5 ± 3 points of title chance (report, section 4). That used the research's price curve, which overpriced players at ADP 6 to 24 by $12 to $18. With this package's curve the same replay gives about +1 to +3, which could be luck. In P-Vegas alone the held-back seasons showed no gain. So the screen shows both numbers and leaves the decision to the person bidding. It must be live before the first August 2027 draft.

## Goals

1. A Sleeper league with past auctions gets prices that are the 50/50 mix, plus a suggested bid.
2. A league without them (first season, mock draft, ESPN, Sleeper down) gets exactly today's board.
3. The board says which prices it is showing and from which seasons.

## Non-goals

Paying up for stars, nomination advice (the report says don't build either), ESPN history, keeper price inflation, and the snake board (package J).

## Approaches

| Option | Trade-off |
|---|---|
| **Learn a curve from ADP to dollars out of the room's past auctions (picked)** | It is what the research tested. It needs each past season's ADP, which Sleeper still serves and which is fixed at draft time |
| Average each price rank (the dearest player costs $X, the next $Y) | No ADP needed, but it cannot say what the room pays for a given player or position, and it was never tested |
| Ship a curve fitted offline | No calls on draft day, but it only fits P-Vegas and goes stale every year |

## How it works

**Read** (`ingest/sleeper/past_auctions.py`). Follow `previous_league_id` back up to five seasons. From each, keep the completed auction's sales of QBs, RBs, WRs and TEs and those players' ADP for that season, in the format of the league being drafted now. Skip:

- keepers, whose price was not bid;
- a season that was a snake draft, or where under 85% of the money was spent;
- a season where fewer than half the players sold have an ADP, because the rest would all look like last-round picks;
- a season with fewer than six such sales per team, as when most players are kept;
- a season Sleeper no longer has or answers for in an unexpected shape. The other seasons still count.

**Fit** (`engine/auction.py`). The curve from `scripts/research/pool_auction.py`: log dollars above $1 as a cubic in log ADP, with a level and slope for QB, RB and TE. ADP is taken relative to the league's number of starting spots, so a year with a different lineup still counts. Budgets are put on a $200 scale.

**One change from the research (my call).** The research fitted log dollars. On the P-Vegas auctions of 2022 to 2025, predicting each season from the other three, that priced the first few picks about $8 too low, and the 1st pick below the 8th. Fitting the same curve to dollars fixes it: the average miss falls from $3.66 to $3.12, and from $6.83 to $4.91 for players with an ADP of 40 or better. Prices also never rise as ADP gets worse, and never pass the most the room has paid. The report's +5 was measured with the log version; see Why for the replay with this one. Against the real 2026 P-Vegas auction, which the curve had not seen, the mixed prices missed by $2.53 a player on average and our value alone by $3.74.

A past season with a different number of startable quarterbacks (P-Vegas was superflex in 2025) loses its QB sales, and its other prices are rescaled to the money those positions get in matching seasons. If no past season matches, there is no curve and prices stay as today.

**Price.** The curve is applied to this year's ADP and scaled so the players who will be bought use up the room's money. Then `price = (our value + room price) / 2`. Kickers and defenses keep our value. No ADP means last-round ADP.

**Bid.** `bid = 1 + 0.9 x (adjusted price - 1)`, rounded down to a whole dollar and never above "Your max". The adjusted price already includes live inflation, as in the research.

**Where the mix goes (my call).** It replaces the baseline, so Fair $, Adj $, inflation, the position budget, the optimal plan and pick grades all agree. The plan's target prices are what a player should cost, not the 10% under bid, so the plan stays affordable.

**On the board.** A "Bid $" column, a "Bid up to" figure and an "Our value / Room pays" line for the player on the block, and one line above the table naming the seasons used. None of these appear without past prices.

**Speed and failure.** Reading the history takes about twenty requests, so it runs in the background and is kept for a day. The first board waits up to two seconds for it; if it takes longer, the board opens with today's prices and switches over at the next poll. If Sleeper is down, the board keeps today's prices (or the last curve), logs why, and tries again after 15 minutes. A failure never breaks or stalls the board.

## Checks

- Unit tests for the reader, curve, mix and bid, and board tests for with, without and failed history.
- Leave-one-season-out on the real P-Vegas auctions in the repo's snapshot: the correlation with real prices must stay above 0.9 and the average miss under $4. Our own value can't be compared there, because the snapshot's projections for past seasons were overwritten.
