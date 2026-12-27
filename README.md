# fantasy-football-draft-optimizer

Once a league's draft is complete, its page becomes the **season view** —
a luck-adjusted power ranking (overall and by position, starters or full
roster), your roster with rest-of-season / dynasty values, the league
standings, and — for Sleeper dynasty/keeper leagues — a draft-capital
ranking.
The season screen's **Lineup** tab shows this week's optimal starting
lineup against what you actually have set, lock-aware (a player whose
game has already started is never suggested as a swap). Weekly
projections for quarterbacks, running backs, receivers and tight ends
average Sleeper's and ESPN's; if one is down, the other is used.

In the last day before an outdoor game, rain and strong gusts lower those
projections in the lineup and this week's pickups, and the page says so. The
forecast comes from [Open-Meteo](https://open-meteo.com) (CC BY 4.0, free for
non-commercial use), which is only sent the stadiums' coordinates.

Dynasty values cover this season and the next five. A model trained on
every NFL season since 1999, scored with your league's own settings,
forecasts the later ones from a player's level, age, draft pick and past
seasons, with injuries, lost jobs and retirement included. Rebuild its data
twice a year, after the NFL draft and after the regular season, with
`uv run python scripts/build_nfl_history.py <last finished season>`. The
data comes from [nflverse](https://github.com/nflverse/nflverse-data)
(CC BY 4.0).

The **Trades** tab shows every real trade in the league (not just yours),
each with its value at the moment it happened and how that trade has
played out since -- draft picks included, valued from real historical
rookie-draft outcomes rather than a guessed chart. A **Propose a trade**
button opens the Trade Machine, a what-if calculator: pick players and
future picks from your roster and any other team's, and the value/
differential updates live as you go. Nothing built there is saved --
only real, completed trades ever show up in the ledger above it.
It also shows how the trade would change either side's roster needs --
positional rank and depth severity before and after -- so a trade that
looks good on value alone doesn't quietly leave you thin at a position,
or hand your trade partner a rank jump you didn't mean to give them.

The **Targets** tab ranks specific players on other teams worth trading
for league-wide -- your weak positions matched against real surplus
elsewhere, each paired with a value-matched offer from your own roster
that only ever surfaces when it's fair to your trade partner *and*
actually raises your own team's total value. The same suggestions also
appear inside the Trade Machine itself once you've picked a partner, so
you're never stuck guessing what else to ask for.

In a dynasty league, every suggestion also shows our rank beside the
market's, and nothing is suggested that costs far more than market price.
The list adds one-for-one swaps for players the app values more than the
market does. Market ranks come from [RosterAudit](https://rosteraudit.com),
whose terms allow personal, non-commercial use with credit.

The **Waivers** tab (FAAB leagues only) recommends free-agent adds, which
bench player to drop for each, and how much to bid -- respecting roster
construction (it won't suggest stockpiling QBs or TEs beyond what you can
usefully start), with bid amounts fit from your own leagues' real
historical waiver-claim outcomes. Outside dynasty it also looks at this
week's lineup: free agents who beat one of your starters, and players who pay
off if somebody questionable sits, with how likely that is and what they add.
The ones already on your bench are marked to keep, and are never suggested as
the player to drop.

The **Chopped** tab (Sleeper Chopped leagues only) shows each surviving
team's chance of having the week's lowest score and being cut, updated as
games finish. From week 4 it also warns you if you're among the teams that
have spent the least FAAB.

The **Scorecard** tab shows how good FFDO's own recommendations have
actually been -- weeks your lineup rec was followed and points left on the
bench when it wasn't, how your trades have played out since, your FAAB
claim win rate and bid efficiency, and a grade breakdown for your own
draft picks.

What's planned for 2027, and why, is in the [roadmap](docs/roadmap.md).

## Running it

Install dependencies:

```
uv sync
```

Run the tests:

```
uv run pytest
```

Start the server for draft day:

```
uv run uvicorn ffdo.api.app:app --port 8000
```

Then open `http://localhost:8000` in a browser and connect a provider
(Sleeper username, or ESPN `espn_s2` / `SWID` cookies), then pick which
leagues to track.

To run it on a Raspberry Pi or other Home Assistant OS device, see
[Running on Home Assistant OS](docs/home-assistant.md).

For a zero-config dev league, run `uv run python scripts/seed_dev_league.py`
to track the pinned 2026 auction league into `data/ffdo.db`.
