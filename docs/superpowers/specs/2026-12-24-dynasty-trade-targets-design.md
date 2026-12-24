# Dynasty trade targets (package H): design

Noah asked for the next roadmap items on 2026-12-24 and picked RosterAudit as the source of market ranks. The points marked **my call** were not discussed first and are easy to change.

## Why

In dynasty, trading for players the app values more than the market does gained about 1 point of title chance a season (report, item 13), but only without overpaying. Up to about 15% over market price it held up. At twice that it lost half a point. The app doesn't know market prices today, so it can't tell the two apart.

## Goals

1. Every dynasty suggestion shows our rank and the market's rank for each player.
2. No suggestion asks you to pay far above market rank.
3. The trades the research tested are among the suggestions.
4. Redraft, keeper and ESPN leagues get exactly what they get today.

## Where the ranks come from

| Source | Terms | Decision |
|---|---|---|
| FantasyPros, through DynastyProcess's free copy (what the research used) | FantasyPros' site allows one personal copy and otherwise needs written permission. Nothing says the free copy has it | Not used |
| FantasyPros' own API | Personal use is fine with credit, but live use needs a paid subscription | Not used |
| **RosterAudit** | Free API for personal, non-commercial use. Shown values must credit and link to it. 200 requests a minute | **Picked by Noah** |
| Sleeper's dynasty ADP | Already in the app | Startup drafts only, and furthest from the expert rankings |

RosterAudit's values come from real Sleeper trades and carry Sleeper player ids. On 2026-12-24 its superflex ranks were a median 12% from the experts' for the top 250 players, against 21% for Sleeper's ADP. Its price for a mid first (69th) and second (117th) is close to what the research measured in real trades (60 to 65 and 120 to 135). Still, the +1 point was measured with the experts' rankings, not these.

The app is non-commercial. If that changes, the terms have to be checked again. No RosterAudit data is stored in this repository.

## How it works

**Read** (`ingest/rosteraudit.py`). Two requests, for player and pick values, kept for a day and refreshed in the background. A league uses the superflex or one-quarterback column to match its lineup, and the tight-end-premium list if tight ends get extra points per catch. RosterAudit has no separate half-PPR values: its half-PPR list is the same as its PPR one.

**Rank** (`engine/dynasty_market.py`). Quarterbacks, running backs, receivers and tight ends, ranked 1 to n by market value. Our rank is by our value over the same players.

**Price.** A package's market price is the sum of its parts, expressed as the rank of a single player worth that much. Adding parts up overstates what a two-for-one is worth to the partner, so it errs towards paying less. Overpaying is measured as in the research, `ln(rank received + 5) - ln(rank paid + 5)`, and the limit is 0.25: for the 40th-ranked player you must get at least about the 53rd.

**Two kinds of suggestion:**

- **Market swaps (new, my call to add).** One player for one player, as tested: the partner gets the player the market ranks at least as high, you get the one we value more. Nobody drops below 2 QB, 3 RB, 4 WR and 1 TE, and you only offer players in the market's top 250, as in the research.
  Players who are out or on injured reserve are left out. The app values them at zero even in dynasty, so without this it offered Lamar Jackson (on IR, 25th in the market) for whoever it could get.
- **Need fits (today's).** Unchanged, except that every player must have a market rank and the price must be inside the limit.

Both go into one list, by value gained. Each target appears once and each of your players at most twice, so one mispriced player can't fill the list (my call).

**On screen.** The Targets tab shows both ranks under each trade, and the Trade Machine shows the market rank beside each player and pick. Both credit and link to RosterAudit.

**When RosterAudit is down.** The last ranks are used, however old. If there have been none since the app started, dynasty leagues get no suggestions and a line saying why, because the price can't be checked (my call). The Trade Machine still works, without ranks.

## Limits

- The research made these trades before each season, with preseason values. During a season our values also follow points scored so far, which wasn't tested. The Targets tab says so.
- Our values also drop for games already missed, so a player back from a long injury can look too cheap to keep. Fixing how dynasty values treat injuries would change every dynasty screen, so it is left for its own pull request.

## Approaches considered

- **Check today's suggestions against the market only.** Smallest change, but those trades match players on *our* value, which isn't what the research tested.
- **Replace them with swaps only.** Loses two-for-one and pick offers that fill a need.
- **Both, with one price limit (picked).**

## Not in this package

Suggesting to sell picks outright, rebuild advice, and ESPN leagues, which have no trade suggestions today.
