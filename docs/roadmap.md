# Roadmap for the 2027 season

What to build, in what order, and how to split it between AI sessions. The evidence behind each item is in the [research report](research/optimizer-research-report.md); item numbers match its section 7. Tick a box when its pull request merges.

What comes next, an advisor that uses a language model, is planned in the [advisor roadmap](advisor-roadmap.md).

## The packages

One package is one session, one branch and one pull request into `main`.

| | Package | Items | Main files it owns | Needs first | Size |
|---|---|---|---|---|---|
| ☑ | **A. Honest trade math** | 11 pick values, 12 no negative values | `engine/pick_value.py`, `engine/trade_value.py`, `engine/trade_targets.py`, `PICK_VALUE_CURVE` in `domain/constants.py` | – | Small |
| ☑ | **B. Small draft and lineup fixes** | 4 bye weeks from the schedule, 2 ADP in the league's format, 6 FLEX by points | bye table in `domain/constants.py`, `api/app.py` near line 1010, `engine/weekly_lineup.py` | – | Small |
| ☑ | **C. One source of player values** | 7 ESPN averaged with Sleeper, plus the groundwork below | `api/app.py`, `ingest/projections.py`, `ingest/sleeper/`, `ingest/espn/` | B | Medium |
| ☑ | **D. Record the season** | Everything under "What the app should record" in the report | New module, `api/store.py` | – | Medium |
| ☑ | **E. Rest-of-season value** | 9 weekly projections in waivers and trades | `engine/ros_value.py` | C | Medium |
| ☑ | **F. Auction prices** | 5 mix with the room's prices, bid 10% under | `engine/auction.py`, auction half of `api/board.py` | – | Medium |
| ☑ | **G. Late-scratch alert** | 8 | `engine/weekly_lineup.py`, lineup part of `web/season/` | C | Medium |
| ☑ | **H. Dynasty trade targets** | 13 market rank beside our value | `engine/trade_targets.py`, trade part of `web/season/` | A, E | Medium |
| ☑ | **I. Chopped screen** | 10 risk of being cut, hoarding warning | New engine file and new screen | C | Medium |
| ☑ | **J. Snake option (optional)** | 3 opponent model, 1 ADP mix as a switch, off by default | `engine/opponents.py`, `engine/snake_mix.py`, snake half of `api/board.py` | B, F | Medium |

**Package C is the groundwork.** `api/app.py` calls `roster_value` separately in nine places and fetches weekly projections in four. Do this before anything that changes either:

1. Put each behind one helper, with no change in behavior.
2. Fix the known bug where trade targets never value free agents. The `xfail` test in `tests/api/test_home_summary_endpoint.py` covers it.
3. Average the two projection sources inside that one helper.

## The order

```mermaid
flowchart LR
  A[A. Trade math] --> H[H. Dynasty targets]
  B[B. Small fixes] --> C[C. One source of values]
  C --> E[E. Rest-of-season value] --> H
  C --> G[G. Scratch alert]
  C --> I[I. Chopped]
  B --> J[J. Snake option]
  F[F. Auction prices] --> J
  D[D. Record the season]
```

| Wave | When | Run side by side | Why it's safe |
|---|---|---|---|
| 1 | Now | A and B | Different files, apart from separate tables in `constants.py` |
| 2 | Spring | C and D | D is a new module. Nothing else may touch `app.py` while C is open |
| 3 | By July | E and F | One is season value, the other is the draft room |
| 4 | August | G and I, then H, then J if there's time | G and H both change the season screen, so not together |

**Hard deadlines:** D and F must be live before the first August draft. Draft-day projections can't be recovered later. G is needed by week 1.

## Rules for working in parallel

1. **Split by file, not by feature idea.** Two sessions may run together only if their files don't overlap.
2. **Two sessions at a time, three at most.** Your review time is the limit, not the coding.
3. **Every branch starts from the latest `main` and merges into `main`.** Never stack one pull request on another. That is how #49 and #50 missed `main`.
4. **One change per pull request,** so if results get worse you know which change did it.
5. **Shared engine files keep their current behavior by default.** `engine/replacement.py` is used almost everywhere, so package J should add an option, not change the default.
6. **Small packages go straight to a failing test and a fix.** For medium ones, agree a short spec first, then let subagents build it task by task.
7. **Have a fresh session review each pull request.** It hasn't seen the reasoning, so it is more likely to catch what the builder missed.

## The brief to give each session

> Build package **[letter]** from `docs/roadmap.md`. Read its items in `docs/research/optimizer-research-report.md` first, including what failed.
> Only change the files that package owns, and stop and tell me if you need another one.
> Write a failing test first. Don't add anything the report lists under "Don't build".
> Finish with all tests passing, the package ticked off here, and a pull request into `main`.

## Done when

| Package | Check |
|---|---|
| A | Pick values fall steadily from 1.01 to the last pick and never go below zero. Adding a useless player or pick never lowers a side's total |
| B | All 32 bye weeks match the schedule. A full-PPR league uses full-PPR ADP. The lineup picks the higher projection for FLEX and superflex |
| C | Before step 3, every endpoint returns exactly what it did before. The `xfail` test passes. If one source is down, the other is used |
| D | After a mock draft, that day's projections, ADP, recommendations and picks are saved and can be read back |
| E | The app's formula gives the same values as the "simple half-and-half" one in `scripts/research/exp_ros.py` |
| F | With past prices from the room, prices match the 50/50 mix. Without them, prices stay as they are today |
| G | A starter ruled out an hour before kickoff triggers an alert that names the best replacement |
| H | Every suggestion shows both numbers, and none asks you to pay far above market rank |
| I | Cut risks across all teams add up to 100% |
| J | Off by default. With it off, the board is identical to today's |

## Before you start

- **Copy the research data somewhere permanent.** `data/research/raw` isn't in git and exists only in the worktree where the research ran. Without it, the research checks can't be rerun.
- **This repo is public.** Leaguemates who find it can read these plans.
