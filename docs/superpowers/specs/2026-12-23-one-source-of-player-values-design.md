# One source of player values (roadmap package C)

Approved 2026-12-23. Evidence: `docs/research/optimizer-research-report.md`, items 7 and 9 and section 3 "Dynasty".

## Why

The same player gets different values on different screens, because `api/app.py` values players in nine places and fetches weekly projections in four, each with its own inputs. Three of those differences give bad advice:

- Trade suggestions and the home page never value free agents, so waiver flags on the home page never appear.
- The waiver screen compares free agents with your roster only, not the other teams'. In a real one-QB league that made its five best adds all quarterbacks.
- Trade screens ignore age in dynasty leagues. The research tested values with the age curve, which only the season page uses.

## Goals

1. One function values players for the rest of the season, and one fetches weekly projections. Every screen uses them.
2. A player has the same rest-of-season value on every screen of a league.
3. Weekly projections for QB, RB, WR and TE are the average of Sleeper's and ESPN's.
4. One commit per change, so a moved number can be traced to its cause.

## Decisions

- **Who is valued:** every player with a season projection, whoever owns them. Replacement level then never depends on the screen.
- **Dynasty:** the age curve always applies. Injury history applies when past seasons' stats can be fetched. If they can't, values are computed without it and a warning is logged; the page still loads.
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
