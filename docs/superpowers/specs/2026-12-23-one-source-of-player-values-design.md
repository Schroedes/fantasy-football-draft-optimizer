# One source of player values (roadmap package C)

Approved 2026-12-23. Extended the same day: count every player's points so far. Evidence: `docs/research/optimizer-research-report.md`, items 7 and 9 and section 3 "Dynasty".

## Why

The same player gets different values on different screens, because `api/app.py` values players in nine places and fetches weekly projections in four, each with its own inputs. Four problems give bad advice:

- Trade suggestions and the home page never value free agents, so waiver flags on the home page never appear.
- The waiver screen compares free agents with your roster only, not the other teams'. In a real one-QB league that made its five best adds all quarterbacks.
- Trade screens ignore age in dynasty leagues. The research tested values with the age curve, which only the season page uses.
- Points so far come from league rosters, so a free agent counts as having scored nothing. That undervalues productive free agents in dynasty leagues and overrates idle ones late in other leagues.

## Goals

1. One function values players for the rest of the season, and one fetches weekly projections. Every screen uses them.
2. A player has the same rest-of-season value on every screen of a league.
3. Weekly projections for QB, RB, WR and TE are the average of Sleeper's and ESPN's.
4. One commit per change, so a moved number can be traced to its cause.

## Decisions

- **Who is valued:** every player with a season projection, whoever owns them. Replacement level then never depends on the screen.
- **Dynasty:** the age curve always applies. Injury history applies when past seasons' stats can be fetched. If they can't, values are computed without it and a warning is logged; the page still loads.
- **Points so far:** every player's come from Sleeper's weekly stats, scored with the league's settings. In three real leagues this matched the league's own points in 12,943 of 12,946 player-weeks; the other three were off by 1. None of them starts kickers or defenses: our scoring leaves out points allowed, so a defense's points are too low, the same for every defense. In a Sleeper league the league's own number is used only for a player missing from those stats, because it leaves out weeks when nobody rostered him. In an ESPN league ESPN's own number wins where there is one, because our ESPN scoring table is incomplete for kickers and defenses. It comes from ESPN's season total: the roster feed lists only the current and previous week. The week is the NFL week, not ESPN's matchup number, which stops at the fantasy playoffs.
- **Stats outages:** if weekly stats can't be fetched, the last copy is kept, or only the league's own points are used when there is none, and a warning is logged. A failed fetch of weekly or past-season stats isn't tried again for 15 minutes, so an outage can't slow every page load.
- **Averaging:** per stat, not per point total, so any league's scoring works. ESPN's reader supplies a fixed list of offense stats; for those, a stat one source leaves out counts as 0. Any other stat keeps Sleeper's number.
- **Missing players:** if only one source projects a player (any non-zero offense stat), that source is used alone. The research tested exactly this.
- **Outages:** if one source is down, the other is used and a warning is logged. If both are down, the page fails as it does today. ESPN gets 10 seconds in total, and the result is cached for 15 minutes either way, so an outage can't slow every page load.
- **Kickers and defenses** stay on Sleeper: untested in the research.
- **ESPN's feed is public.** No login cookie is sent.
- **Home page waiver count** leaves out injured-reserve and taxi players as drop candidates, as the waiver screen does.

## Not in this package

The rest-of-season formula (package E), the waiver bid formula, season-long projections from ESPN, and lineup logic.

## Approaches considered

- **Shared helpers in a new `api/player_values.py` (chosen).** Small, testable without the web app, and `app.py` shrinks.
- **Helpers inside `create_app()`.** No new file, but only testable through whole endpoints.
- **Only the three roadmap steps.** Smaller, but trade advice would keep ignoring age and waivers would stay skewed. Rejected by the user.

## Done when

The shared-helper commit changes no endpoint's output. The `xfail` home-page test passes as a normal test. If one projection source is down, the other is used. All tests pass, and package C is ticked in `docs/roadmap.md`.
