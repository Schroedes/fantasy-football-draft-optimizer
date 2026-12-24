# Snake draft option (package J): design

Noah asked for the roadmap work to be picked up on 2026-12-24 and for a finished pull request with a demo. The points marked **my call** were not discussed first and are easy to change.

## Why

The research's best snake strategy ranks players halfway between our value and the room's ADP, minus half of what waiting would still get you, against a more realistic model of how opponents pick. It gained 3 to 4 points of title chance in Noah's leagues, but −0.1 ± 1.7 in 437 drafts from other leagues (report, section 4). The opponent model on its own did hold up: it predicted picks better than the app's in 146 of 147 of those drafts. So this is a switch to try, not a new default.

## Goals

1. With the switch off, the snake board is exactly what it is today.
2. With it on, the board and the draft plan use the tested strategy as a whole.
3. The board says that the switch is experimental and shows both numbers it mixes.

## Non-goals

Changing the default, the auction board, or pick grades (they stay on our own value). Anything on the report's "Don't build" list.

## Approaches

| Option | Trade-off |
|---|---|
| **One switch for the mix and the opponent model, in new engine files (picked)** | It is the combination the research tested, and today's code isn't touched, so "off" can't drift |
| Two switches | Lets the confirmed opponent model run alone, but adds a combination to explain and test for at most half a point |
| Options inside `market.py` and `snake_plan.py` | Fewer files, but every branch there is a way to change today's board by accident |

## How it works

**Value** (`engine/snake_mix.py`). Both halves are season points above replacement, on one scale.

- *Ours*: 0.83 x projection (projections run high because players miss games), minus replacement level. Replacement sits halfway into the league's benches; `replacement_levels` gets an option for that, off by default.
- *Room's*: a line `a + b x log(ADP + 6)` fitted to this season's own players, so ADP turns into the same points.
- *Mix*: the average.

Kickers and defenses were not in the research. They get the same mix (**my call**), because their ADP is what stops the tool from reaching for them.

**Opponents** (`engine/opponents.py`). Each opponent's pick is drawn with odds `exp(-ADP / t + need)`, with `t = 1.87 + 0.127 x pick number`, and `need` the fitted penalty for a position whose starting spots are full. The numbers are in the research README. Opponents take one kicker and one defense (**my call**). In superflex a second quarterback counts as a starter (**my call**; the fit had one-QB leagues only).

**Score.** `weight x (mix - 0.5 x best expected at that position at your following pick)`. The weight is 1 for an open starting spot, 0.85 for FLEX, 0.15 for the bench and half that for deeper bench. When only enough picks are left to fill the starting spots, other positions get no score.

**Plan.** 200 simulated drafts with these opponents, choosing by this score at each of your turns. The expected starting VOR stays on our own value, so it can be compared with the switch on and off.

**Survives** means "still there at your next turn", or at the one after it when you are on the clock. Until the app knows your seat it means one full round, as today.

**Switch.** A checkbox on the snake board, "Room ADP mix (experimental)", remembered per league in the browser. It adds `?room_mix=true` to the board request; the server stores nothing. The random draws are seeded by the number of picks made, so the order doesn't flicker between polls.

**Without ADP** the board stays as today and says so.

## Limits

- Traded picks, third-round reversal and keepers placed in later rounds are not known to the simulation, as today.
- The recorder keeps the first board shown at each number of picks, whichever way the switch was set. A board with the switch on carries `room_mix`.

## Checks

- Unit tests for the option in `replacement_levels`, the values, the opponents, the score and the plan.
- Board tests: without the switch the response has the same fields and the same calls as before.
- The value and opponent formulas are compared with the research's own code (`scripts/research/sim.py`, `snake.py`).
- With the random draws pinned, the switched-off response is byte for byte the one from before, at 0, 28 and 100 picks of a mock draft.
- Not done, needs `data/research/raw`: replaying real drafts with the app's code, as `exp_snake.py` and `pool_snake.py` do.
