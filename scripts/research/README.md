# Optimizer research code

Backs [the report](../../docs/research/optimizer-research-report.md). Nothing here is imported by the app.

## Set up

```
uv venv .venv-research --python 3.12
uv pip install --python .venv-research/Scripts/python.exe -r scripts/research/requirements.txt -e .
set FFDO_DB=<path to the real data/ffdo.db>
.venv-research/Scripts/python.exe scripts/research/archive.py all
```

`archive.py` saves about 190 MB of raw files to `data/research/raw` (git-ignored) with a manifest of URLs, capture times and hashes.
Existing files are kept, so running it again only fills gaps. It reads the league database read-only, never writes cookies to disk, and strips ESPN member IDs (they double as half of the login cookie).
Some 2026 inputs cannot be downloaded again (see "Perishable data"). `leagues.py` also needs a cookie-free copy of the
database at `data/research/db/ffdo_copy.db` for the ESPN scoring settings.

## Rebuild every number

```
.venv-research/Scripts/python.exe scripts/research/run_all.py --clean
```

This deletes everything derived, reruns every step in the right order, and writes one log per step to `data/research/logs/`.

## Which command gives which number

Run each with `.venv-research/Scripts/python.exe scripts/research/<command>`. The later ones need the first five steps of `run_all.py`.

| Report section | Command |
|---|---|
| What cost me in 2026 | `diagnose.py` |
| My drafts, waivers and lineups by season; waiver claim values | `history.py` |
| Projection and ranking accuracy | `projections_eval.py`, `adp_leak.py` |
| How opponents pick | `opponents.py` |
| Snake ideas, real seasons | `exp_snake.py real boomers`, `exp_snake.py real espn` |
| Snake ideas, simulated seasons | `exp_snake.py synth boomers\|espn [--hold]` |
| Smallest effect the snake tests can detect | `exp_snake.py power boomers` |
| Auction prices and simulator check | `auction_prices.py`, `auction.py`, `auction_history.py`, `price_info.py` |
| Auction ideas | `exp_auction.py real`, `exp_auction.py synth [--hold] [--grid]` |
| Lineup methods | `weekly.py`, then `exp_lineup.py` |
| Machine learning that retrains weekly, and wider nflverse data | `exp_ml.py weekly [seed]`, `exp_ml.py preseason` |
| The same models for free agents and trade targets | `exp_ros.py [seed]`, then `exp_ros_mix.py` (needs `exp_ml.py weekly` first) |
| Safer or riskier starters; late scratches | `exp_winprob.py` |
| Rest-of-season value | `ros_eval.py` |
| Chopped | `chopped_history.py`, `chopped.py [--real]` |
| Nine-way 2026 replay | `replay.py --placebo --reps 120` (auction check: `replay.py pvegas --steal .03`) |
| Attempts to break the findings | `stress.py snake`, `stress.py lineup`, `stress.py season` |
| Checks against other people's public leagues | `pool_snake.py opponents`, `pool_snake.py replay`, `pool_auction.py` (`STEAL=.03` or `.25` for the bidding check), `pool_chopped.py --sim`, `pool_moves.py [superflex]` |
| Dynasty values, rookie picks, multi-year trade plans | `dynasty.py`, `dynasty_picks.py`, `dynasty_sim.py [leagues per start year]` |

## Public leagues

`crawl.py` finds public Sleeper leagues through leaguemates and their leaguemates, two steps out and no further: `discover`, `older`, `download`, `download_older`, `dynasty`,
each with an optional limit in minutes. It can be stopped and restarted. It stays well under Sleeper's limit of 1,000 calls a minute; run one at a time, or lower `CRAWL_RATE`.
It saves only listed fields (settings, drafts, rosters, scores, moves). Usernames, manager IDs, league names and chat are held in memory at most, never written.
`test_pool_privacy.py` checks that. `pool.py` loads the files.

## Tests

```
.venv-research/Scripts/python.exe -m pytest scripts/research/tests
```

`test_no_leaks.py` fails if later data can reach a decision. `test_simulator.py` checks scoring, lineups, fairness and the replay.
They skip without the archive, and the app's own environment ignores them.

## Main files

`data.py` loads everything, `tables.py` builds the per-season boards, `sim.py` is the season simulator, `snake.py` and `auction.py`
hold the strategies, `leagues.py` reads the real leagues, `replay.py` replays 2026.

## Fitted opponent model

From 13 real snake drafts. The chance of a pick falls with `exp(-(ADP - best ADP left) / t)`, where `t = 1.87 + 0.127 x pick number`,
plus a roster-need bonus or penalty. Rows are QB, RB, WR, TE; columns are "only FLEX open", "first bench tier", "second bench tier":
`[[0.0, -1.17, -1.51], [-0.72, -0.51, -1.08], [-0.5, -0.45, -0.95], [-1.03, -0.96, -1.6]]`. The app uses `t = 8` throughout and no roster needs.

## Perishable data

The 2026 season files get overwritten. ESPN already replaced its 2026 and 2023 preseason projections with later numbers.
The archive lives only in this worktree's `data/research/raw`. Copy it somewhere safe before removing the worktree.
