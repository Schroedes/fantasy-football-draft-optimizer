# Roadmap for an LLM advisor

What a language model (LLM) could add to the app, in what order to build it, and how to tell whether it helps. It follows the [2027 roadmap](roadmap.md), whose packages A to J are all merged, and uses the same rules. Nothing here is built yet. Written 24 December 2026.

## The short answer

1. **The models keep calculating, and the LLM reads, explains and writes.** Most of the choices you named, such as bench mix and bye weeks, are sums the app can do exactly. An LLM would do them less reliably and cost money each time.
2. **Only an LLM can do three things here:** turn player news into something the models can use, answer questions in plain language, and write a trade offer that suits the other manager.
3. **Build first:** the test bench (K) and the week planner (L), side by side this winter. Neither changes what the app recommends.
4. **Don't let the LLM change a pick until it has earned it.** In the [research report](research/optimizer-research-report.md), a machine-learning lineup model, matchup ratings and Vegas lines all looked useful and added almost nothing on seasons they hadn't seen. Expect the same here until a test says otherwise.
5. **Cost:** about $75 a season with the strongest sensible setup, or about $16 with the cheapest model. These are estimates, worked out below.

## Every idea, ranked by likely benefit against effort

"Calculation" means no LLM is needed. Benefits marked "guess" have no test behind them yet.

| Rank | Idea | Who does the work | Likely benefit | Effort | Package |
|---|---|---|---|---|---|
| 1 | **Bye weeks and thin weeks ahead,** for you and your opponents | Calculation | Medium (guess): one early pickup instead of a rushed one | Medium | L |
| 2 | **Weekly briefing:** one ranked to-do list across all your leagues, with reasons | Calculation ranks, LLM explains | Medium: your own starts scored 1.5 ± 0.5 points a week less than the simple rule. Part of that is the rule knowing who was inactive. The rest is a case for making the app's advice easier to follow | Medium | N |
| 3 | **How each leaguemate bids and trades** | Calculation | Medium: when two or more teams bid, 56% of the winner's money wasn't needed | Medium | O |
| 4 | **Trade offers that suit the other manager** | Calculation finds the fit, **only an LLM** writes the message | Medium: good dynasty trades were worth about 1 point of title chance a season, but only if someone says yes | Small, after N and O | Q |
| 5 | **Player news into signals:** injuries, role changes, coach comments | **Only an LLM** | Unknown. It could catch news before projections do, or projections may already include it | Large | R |
| 6 | **Questions about your team in plain language** | **Only an LLM**, using the app's numbers | Convenience, not points | Medium | P |
| 7 | **How many of each position to keep on the bench** | Calculation | Low to medium (guess). Valuing bench upside in drafts didn't help when tested | Medium | M |
| 8 | **Review of past decisions:** what you overrode and how it went | Calculation, LLM summarizes | Low to medium: shows which of your hunches to trust | Small | S |
| 9 | **Rookie notes before the dynasty draft:** who starts at once, who sits | **Only an LLM** reads the reports, the dynasty model supplies the value | Unknown, and one draft a year is too few to test | Medium | Later |
| 10 | **Reading your opponent to set a safer or riskier lineup** | Calculation | None: it changed the best lineup in 12 of 3,764 matchups | Small | Don't build |

**Your opponents are still worth a look, for other reasons.** Knowing that this week's opponent has no healthy quarterback can make a free agent worth claiming (a guess, not tested), and knowing who is thin at a position tells you whom to offer a trade. Packages L, O and Q cover that.

**Injury outlook is half and half.** The chance that a questionable player sits is already a calculation, from practice reports. What the app can't see is the return date in a coach's quote or "he'll be on a snap count". That part is package R.

## The packages

One package is one session, one branch and one pull request into `main`.

| | Package | What you get | Main files it owns | Needs first | Size |
|---|---|---|---|---|---|
| ☐ | **K. Test bench** | A replay that says whether an LLM's picks beat the app's | `scripts/research/advisor_*.py` | – | Medium |
| ☐ | **L. Week planner** | A tab showing the weeks ahead: byes, holes in your lineup and your opponents', and who could fill them | New `engine/week_planner.py`, new tab in `web/season/` | – | Medium |
| ☐ | **M. Bench mix** | A target for each position in each league, and which bench spot is wasted | New `engine/bench_mix.py`, `engine/waiver_value.py` | L | Medium |
| ☐ | **N. Weekly briefing** | The to-do list on the home screen, plus the API key, spending cap and checks that every later LLM package uses | New `src/ffdo/advisor/`, `config.yaml`, `web/home/` | L | Large |
| ☐ | **O. Leaguemate habits** | How each manager bids and trades, and a bid suggestion that uses it | New `engine/manager_habits.py`, `ingest/sleeper/waivers.py` | – | Medium |
| ☐ | **P. Ask the advisor** | A question box on each league page | `advisor/ask.py`, new panel in `web/season/` | N | Medium |
| ☐ | **Q. Trade offers** | A draft message beside each trade target. You send it yourself | `advisor/offers.py`, trade part of `web/season/` | N, O | Small |
| ☐ | **R. News reader** | Dated notes on injuries and roles. They change no recommendation in 2027 | `advisor/news.py`, `recorder/` | N | Large |
| ☐ | **S. Season review** | What you overrode, and whether you were right | `advisor/review.py`, `engine/scorecard.py` | N | Small |

L, M and O work with no LLM, no key and no running cost.

## The order

```mermaid
flowchart LR
  K[K. Test bench] -. decides .-> X[LLM may change a pick]
  L[L. Week planner] --> M[M. Bench mix]
  L --> N[N. Weekly briefing]
  N --> P[P. Ask]
  N --> Q[Q. Trade offers]
  O[O. Leaguemate habits] --> Q
  N --> R[R. News reader]
  N --> S[S. Season review]
  R -. 2027 results decide .-> X
```

| Wave | When | Run side by side | Why it's safe |
|---|---|---|---|
| 1 | Winter | K and L | K touches only research scripts |
| 2 | Spring | N and O | Separate new modules. Only one of them edits `app.py` at a time |
| 3 | Summer | M and Q, then P | M changes waivers and Q changes trades. P and Q share the season screen, so not together |
| 4 | By week 1 | R, then S during the season | R must record from week 1 to give a full season of evidence |

**Two dates matter.** K should run this winter: it needs models that haven't seen the 2026 season, and the ones that qualify could be retired from September 2027. R must be live by week 1, because news can't be collected fairly afterwards.

## How it would run inside Home Assistant

- **The app calls the Claude API directly** from a background task, as the late-scratch alert already does with Home Assistant. Nothing new runs on the device, and no separate server is needed.
- **It runs on a schedule and saves the answer:** Tuesday before waivers, Thursday, and Sunday morning. Opening a page shows the saved answer, so pages stay fast. Only package P calls the API while you wait.
- **If there is no key, no internet or no budget left,** every page works as it does today and the to-do list appears without the written reasons.
- **The LLM gets a list of options the app has already scored.** It can explain, order or question them, but it can't add a player or a number of its own. Code checks every answer: each player must be on the list and each number must match one it was given. An answer that fails is thrown away and the plain list is shown.
- **It never acts.** It can't set a lineup, make a claim or send an offer.

**Considered and not chosen:** Home Assistant's own [AI Task](https://www.home-assistant.io/actions/ai_task.generate_data/) feature would keep the key in Home Assistant, but it wouldn't work in the copy on your PC and gives less control over cost and checks. A model running on the device would keep all data home, but I don't expect a small device to run one that is good enough.

## Where the API key would live

- **In the app's Configuration tab in Home Assistant,** as an optional password field beside `notify_service`. On your PC, in the `ANTHROPIC_API_KEY` environment variable.
- **It isn't encrypted there.** Home Assistant hands options to the app as a plain file, and I found nothing saying backups encrypt it. Treat backups as holding a password, as you already must for the ESPN cookies.
- **The app has no login,** so anyone on your home network could make it spend money. Three limits cover that: no page ever returns the key, the app stops at a monthly cap you set, and the key gets its own workspace in the Claude Console with a [monthly spend limit](https://support.claude.com/en/articles/9796807-creating-and-managing-workspaces). Buy credits in advance and leave auto-reload off.

## What it would cost

[Prices](https://platform.claude.com/docs/en/about-claude/pricing) on 24 December 2026, per million tokens (a token is about half a word):

| Model | Input | Output |
|---|---|---|
| Claude Opus 5.6 | $4 | $20 |
| Claude Sonnet 5.6 | $2 | $10 |
| Claude Haiku 5.5 | $0.10 | $0.50 |

Web searches cost $10 per 1,000 on top. Estimated cost for a 17-week season with six leagues:

| Use | Assumed size | Opus 5.6 | Sonnet 5.6 | Haiku 5.5 |
|---|---|---|---|---|
| Briefing, 3 a week per league | 8,000 tokens in, 3,000 out | $28 | $14 | $1 |
| Questions, 10 a week | 25,000 in, 3,000 out | $27 | $14 | $1 |
| Trade offers, 5 a week | 3,000 in, 1,000 out | $3 | $1 | under $1 |
| News, 40 players a week | 15,000 in, 500 out, 2 searches | $61 | $37 | $15 |
| **Everything** | | **$119** | **$66** | **$16** |

- **My pick is Opus 5.6 for everything except news, and Haiku 5.5 for news: about $73 a season,** or $18 a month. News is plain reading, and most of its Haiku cost is the searches.
- **The token sizes are guesses.** N should measure them with the API's free token counter before anything is switched on.
- **Testing costs extra, once.** Package K needs about 1,600 decisions. At about 3,000 tokens in and 1,500 out, with the 50% batch discount, that is about $34 on Opus 5.5.
- **You may already have credits.** Claude Max, Ultra and Team plans [include monthly API credits](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers) ($100 on Max). Pro doesn't. Otherwise the smallest purchase is $5.

## What would leave your home

| Sent to Anthropic | Never sent |
|---|---|
| Player names, projections, values and injury status | ESPN cookies and your Sleeper or ESPN user ID |
| Scoring and roster rules | League names and league IDs |
| Every team's roster, record and waiver budget, as "Team 1" to "Team 12" | Manager names and team names |
| Whatever you type into the question box | Your email, your home address or anything else in Home Assistant |

- The app would build each request from a short list of allowed fields, so a new field stays home until someone adds it. Real team names are filled in on your device after the answer returns.
- Anthropic says it [deletes API data within 30 days](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-commercial-api-data), with exceptions such as misuse, and [doesn't train on it](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention) without permission.
- Package R would also search the web for player names. Those searches say nothing about your leagues.

## How we'd test it

**The trap: an LLM may already know the results.** Asked about week 5 of 2024, it can remember who scored. Researchers have found that [tests on past events often flatter LLMs](https://arxiv.org/html/2506.00723v1) for this reason. The report's 2018–25 seasons are therefore useless for judging an LLM's picks, although they still work for L, M and O.

**The 2026 season is a fair test, but only with some models.** Published [training cutoffs](https://platform.claude.com/docs/en/about-claude/models/overview) decide which:

| Model | Knows events up to | 2026 season |
|---|---|---|
| Opus 5.5, Sonnet 5.5, Haiku 5.5 | June 2026 | All of it is unseen |
| Opus 5.6, Sonnet 5.6 | October 2026 | Only November onward is unseen |

**Test 1, this winter (package K).** Take close calls from 2026 lineups in public leagues, where the app's top two options are within 2 points. Give the model exactly what the app knew and record its choice.

- Compare points scored against the app's pick, and against two decoys: a random choice between the two, and the same model shown made-up player names. If the decoys do as well, the model isn't reasoning about anything real.
- First ask the model for some 2026 results. If it knows any, the test is void.
- **How many are needed:** two similar starters differ by about 10 points from luck alone. It takes about 400 decisions where the model disagrees with the app to measure its gain to ± 0.5 points. Your own leagues give at most about 85 a season, so they can't settle it. Public leagues can.
- **Limit:** projections downloaded after the fact already know who was inactive, so this can test judgment between two active players but not injury calls.

**Test 2, during 2027 (package R and the briefing).** The LLM makes its own picks and injury calls before kickoff. They are saved with a timestamp and not shown as advice.

- **Injury calls** are scored against the practice-report odds the app uses now. About 20 quarterbacks, backs, receivers and tight ends are listed as questionable each week, or 350 a season (352 in 2025), which is enough to see a clear improvement.
- **Role changes** are scored by whether flagged players beat their projection over the next three weeks by more than unflagged ones.

**The bar for letting it change a pick:** at least 0.5 points better per changed decision, more than two standard errors above zero, and better than both decoys. If it misses, the LLM stays an explainer. That is still a useful result, and it costs about $34 to find out.

## Done when

| Package | Check |
|---|---|
| K | The replay gives one table with the gain, its error and both decoys. A model that knows 2026 results is rejected automatically |
| L | On past seasons, using only what was known at the time, it names the weeks when a team really couldn't fill its lineup. An early pickup it suggests beats waiting until that week |
| M | Teams following the target score more than the same teams with their real bench, in most past seasons and in leagues not used to choose the target. If not, show the counts without advice |
| N | On 50 saved weeks, no briefing contains a wrong number or a player who isn't an option. With no key the app behaves as today. The cap stops spending. No name or ID appears in any request |
| O | On bids it hasn't seen, it predicts the winning price better than one curve for everyone. If not, show the habits and leave the bid suggestion alone |
| P | It answers 30 prepared questions with the app's own numbers, and says so when the app doesn't know |
| Q | Every offer is one the app already rates as fair, and nothing is ever sent |
| R | Every note has a source and a date, and changes no recommendation in 2027 |
| S | Its totals match the Scorecard tab |

After four weeks of briefings, check whether you read the reasons or only the list. If only the list, turn the LLM part off and keep the list.

## Don't build

- **LLM projections or player values.** The current ones have been tested over many seasons.
- **Safe-or-risky lineups based on the opponent.** Tested, worthless.
- **Live advice during a draft.** The clock is short, and the report found that following the existing plan matters more than any tweak to it.
- **Reading league chat.** It would send other people's messages out of your home.
- **Anything that acts by itself.** You press the button.

## Before you start

- **K needs the 2026 public-league files** from the research archive (`data/research/raw`), which isn't in git. Confirm they still exist, or download the leagues again.
- **Early in a season, it isn't known how far ahead Sleeper publishes weekly projections.** Week 18 was up in week 16. L should fall back to season value and the bye schedule.
- **Check prices, cutoffs and retirement dates again** when each LLM package starts.
