# What would make FFDO win your leagues?

Research report, 23 December 2026. **Updated after checking the main findings against public leagues found through your leaguemates (section 4). That check changed several recommendations.** The code and the commands behind every number are in [scripts/research](../../scripts/research/README.md).

## The short answer

**1. What cost you in 2026? Mostly luck, not decisions.** In the three normal redraft leagues your team scored the 2nd, 2nd and 4th most points. A team that good still usually loses in a six-team playoff. Your chances on entering the playoffs were about 30% (P-Vegas), 28% (Boomers), 12% (ESPN) and 11% (GDK), which adds up to less than one expected title. What else cost you:

- **Room Temp IQ:** a weak roster and losing trades. Schedule luck played no part.
- **Chopped:** in week 8 a lineup projected for 136 points scored 91, and no lineup on your roster could have done better.
- **ESPN:** lineup choices cost about 38 points over the season, or 0.4 wins.

**2. What should change?** In order of value:

| Rank | Change | Expected gain in title chance | Confidence |
|---|---|---|---|
| 1 | **Auction:** price players at a 50/50 mix of our value and the room's usual price, and bid 10% under it | about +2 to +5 points (plausible range −1 to +11) | Medium |
| 2 | **Waivers and trades:** use weekly projections in rest-of-season value | about +0.3 points per week per pickup, more for a well-chosen trade; not converted to title chance | High |
| 3 | **Lineups:** warn about late scratches, average ESPN's projections with Sleeper's, and fill superflex by projected points | about +2 points if you would otherwise miss late scratches; the second source adds about 0.2 points per week; the superflex fix 1 to 2 points per week | High |
| 4 | **Snake:** mix the room's own ADP into the rankings | 0 to +4 points; it did not hold up in other leagues' drafts | Low |

**For your dynasty leagues:** fix the app's rookie-pick values, which are close to random and can make giving away a good pick look like a gain. Then trade by the app's player values, and in GDK sell future picks for players who help now. Each plan is worth about 1 point of title chance a season, and only if you don't overpay (section 3).

An average team in a 12-team league wins 8% of the time. **The app's current draft plan is already strong:** placed in real seats of 437 real snake drafts, it won 20.7% against 11.7% for the managers who sat there, with everything after the draft handled the same way. Fed only dated expert rankings, the lead was smaller (+4.3 ± 1.0). Following the plan matters more than any tweak to it.

**3. Which data sources are worth adding?** **ESPN's weekly projections**, averaged with Sleeper's: +0.2 points per week in 258 league-seasons I hadn't used before. The room's own auction prices are worth using too, and the app can already read them. Vegas lines, matchup ratings, usage stats, expert rankings, injury history and a machine-learning model did not add enough to justify building them.

**4. How would 2026 have gone with the improved models?** No better overall. The improved draft would have helped in ESPN (title chance 14% to about 25%), made little difference in Boomers, and done much worse than your own auction in P-Vegas. That auction was the best draft in the league and your best there on record. One season proves little, but the replay does not flatter the new model.

### How to read the numbers

- **"Points" of title chance** are percentage points: 15% to 18% is +3.
- **± is one standard error.** Double it for a rough 95% range.
- **1 extra fantasy point per week is worth about 2 points of title chance** in the simulator.
- **Held-back seasons** are 2023–25 for drafts and 2023–26 for lineups. I chose settings on earlier seasons and used the later ones to check.

---

## 1. What cost you in 2026

For each team I replayed the season in steps: the drafted roster with no moves, then with trades, then with waivers, then the lineups really started. Every step uses the same automatic lineup-setter, so each difference belongs to one kind of decision. Everything is compared with the median team in that league. Data runs through week 15.

| League | Record | Points rank | Draft | Trades | Waivers | Lineups | Head-to-head wins: real / expected | Title chance entering playoffs |
|---|---|---|---|---|---|---|---|---|
| P-Vegas (auction) | 17-9 | 2 of 12 | **+4.4 wins** (best) | −0.7 | −0.7 | +0.9 (best) | 8 / 9.0 | 30% |
| Boomers (snake) | 18-10 | 2 of 12 | +1.3 | 0 | −0.4 | +0.6 | 9 / 8.3 | 28% |
| ESPN (snake) | 8-6 | 4 of 10 | +0.4 | 0 | +0.2 | −0.4 | 8 / 8.1 | 12% |
| GDK (dynasty) | 20-8 | 3 of 12 | +1.1 | **+2.7** | 0 | +0.3 | 8 / 10.1 | 11% |
| Room Temp IQ (dynasty) | 7-21 | 8 of 12 | −1.1 | **−1.9** | −0.8 (worst) | −0.3 | 4 / 4.3 | 0% |

Wins include the extra game against the league median where a league uses one. For the two dynasty leagues, "draft" means the roster you started the year with.

- **P-Vegas:** you faced the most points of any team and still finished second. You're in the week 16 final.
- **Boomers:** you're in the week 16 semifinal.
- **ESPN:** you also faced the most points. You lost the week 15 quarterfinal 122–132.
- **GDK:** schedule luck cost about two wins. A random schedule treats you that badly 15% of the time.
- **Room Temp IQ:** you missed the playoffs in every shuffled schedule, so this one was the roster.
- **Chopped:** you were near the bottom only in weeks 5, 7 and 8. You spent just $71 of your $1,000 in the first four weeks, then $573 in week 6, mostly on St. Brown and Nabers. In week 8 your lineup still had the lowest projection of the six teams left, and Lamar Jackson scored 0.

**Is "mostly luck" too convenient?** I tested it by changing how much regular-season scoring carries into the playoffs, from 40% to 90%. Expected titles stayed between 0.81 and 0.84 across the four playoff teams. Winning none of the four would happen about 40% of the time.

**A longer look is less flattering.** Over 16 redraft league-seasons since 2021, your drafts averaged 4.4 ± 2.5 points per week *below* the median team, and beat it in 7 of 16. All three 2026 drafts beat it; only 4 of the 13 before did. Waivers were your strength (+3.0 ± 1.9), partly because a bad draft leaves more to gain. **Over the years, drafting is where you have the most to gain, even though 2026 was good.**

---

## 2. How I tested ideas, and what the tests can't see

I built a season simulator that scores decisions, not predictions. It drafts against opponents, sets weekly lineups, makes waiver moves and plays out the season and playoffs. "The current tool" is the app's own value code, not my approximation.

There are two test beds:

- **Real seasons, 2018–2025.** These are the honest test, but eight seasons is a small sample. **The smallest gain they can reliably detect is about 4 to 5 points of title chance for a change to the current tool, and nearly 9 for a completely different ranking.** An idea worth +2 can easily look like zero here.
- **Simulated seasons (400–600 each).** These use real preseason boards, with results borrowed from real players ranked in similar spots. They can detect gains of about 1 point. They show whether a *strategy* is sound, but not whether one source *knows players* better.

I trust an idea when both test beds agree.

**Rules I kept:**

- Injured and unplayed players stay in every sample and count as zeros.
- Choices use only information dated before kickoff. Automated tests fail if later data gets in.
- Every comparison uses the same opponents and the same luck.

**Known limits:**

- **ESPN's old preseason projections carry no date.** They pass every leak check I could devise: accuracy similar to dated rankings, and full projections for players hurt in week 1. I still can't prove when they were saved. Rebuilding the test on dated expert rankings cut the snake gain to +1.7 to +1.9 points, still positive in 5 of 6 seasons.
- **Two seasons are damaged.** ESPN overwrote its 2023 and 2026 files. For 2023 I scaled up week 1 projections; for 2026 I used the app's own 22 August snapshot.
- **Weekly projections know who was active.** This helps every method equally, but it makes all of them look a little better than they would have on Friday.
- **Kickers and defenses are left out** of the draft tests.
- **Simulated opponents are a bit too easy,** especially in the auction, so trust the differences and not the levels.

I tried roughly 190 variants in all. With that many, a few will look good by chance, so I recommend a setting only if its neighbors work too.

---

## 3. Results by idea

### Snake drafts

**Update: the gain below did not hold up in other leagues' real drafts. See section 4.**

The app's opponent model is measurably wrong. It assumes the same randomness all draft long. In 13 real drafts from your leagues, opponents stick close to ADP early (a spread of about 3 picks at pick 12) and drift later (17 at pick 120). A fitted version predicted held-out picks better in 12 of 13 drafts.

**Gain in title chance over following the app's plan:**

| Strategy | Boomers, 8 real seasons | ESPN, 8 real seasons | Simulated: Boomers / ESPN |
|---|---|---|---|
| **Proposed: 50/50 value and room ADP, plus half the cost of waiting** | **+3.9 ± 1.5** (7 of 8) | **+3.2 ± 1.6** (6 of 8) | **+3.7 / +4.6** |
| … held-back seasons only | +5.1 ± 2.0 (3 of 3) | +1.2 ± 2.9 (2 of 3) | +2.8 / +5.6 |
| Same mix without the waiting term | +2.6 ± 1.8 | +4.0 ± 1.5 | +3.7 / +4.3 |
| Fixed opponent model only | +2.1 ± 0.6 | +0.7 ± 0.5 | +2.0 / +2.0 |
| App's own cost-of-waiting table instead of its plan | +2.4 ± 0.6 | +1.3 ± 0.9 | +1.6 / +1.3 |
| Room's ADP, never reaching | +1.7 ± 3.2 | +2.6 ± 3.0 | +1.4 / +3.1 |
| Expert rankings | −2.1 ± 3.9 | −0.9 ± 3.0 | +1.0 / +3.2 |
| Average opponent | −3.8 ± 3.0 | −2.4 ± 2.7 | −4.8 / −3.2 |

**Why it works:** projections know things ADP doesn't, and ADP knows things projections don't. Averaging them also stops the tool from reaching for a player who would still be there a round later.

**It has to be the room's own ADP.** With Fantasy Football Calculator's ADP instead of Sleeper's, the gain almost vanished (+0.6 and 0.0).

**Didn't help:** penalizing injury-prone players, valuing bench upside, simulating whole seasons at each pick, limiting the team to one QB and one TE, and correcting projections by position.

### Auction (P-Vegas)

**Update: 27 auctions from other leagues support the mix. See section 4.** In your own room alone, nothing was proven. The best idea was a 50/50 mix of our value and this room's usual price, bidding about 10% under it.

| Strategy, against bidding to the app's price | Simulated | Real, all 8 seasons | Real, held-back only |
|---|---|---|---|
| Mix, bid 10% under | +3.2 ± 0.7 | +1.9 ± 0.9 (6 of 8) | **0.0 ± 1.0** (1 of 3) |
| Mix, bid full price | +1.8 ± 0.6 | +0.7 ± 0.7 | +0.8 ± 0.5 |
| Pay up for stars | −1.5 ± 0.7 | −1.4 ± 1.4 | −1.3 ± 2.6 |
| Nominate your own targets | +2.0 ± 0.7 | −1.3 ± 1.1 | −2.6 ± 1.6 |

- The app's prices already track this room well (correlation 0.91 to 0.97), so there is less to fix.
- Players your room values at $45 or more sell at $48 on average, but anywhere from $38 to $62. **The bargains are in that spread, so patience matters more than the exact price.**
- In 72 real team-seasons, spending more on two stars showed no benefit. Your $128 on Nacua and Gibbs worked in 2026, but I wouldn't treat it as a formula.

### Weekly lineups

I replayed 4,433 real lineups from every team in your leagues, 2021–2026.

| Method | Points per week over the app's rule | Held-back seasons | Seasons ahead |
|---|---|---|---|
| **Fill FLEX by projected points, not value over replacement** | **+0.35 ± 0.06** | **+0.42** | 6 of 6 |
| … and average Sleeper with ESPN | +0.75 ± 0.12 | +0.54 | 6 of 6 |
| … and add Vegas lines | +0.80 ± 0.13 | +0.59 | 6 of 6 |
| … and add matchup ratings | +0.78 ± 0.13 | +0.62 | 6 of 6 |
| … and add usage stats | +0.68 ± 0.13 | +0.52 | 6 of 6 |
| … and add expert ranks (weighted) | +0.86 ± 0.13 | +0.71 | 6 of 6 |
| Machine-learning model, 22 inputs | +1.27 ± 0.16 | +0.54 | 6 of 6 |
| What managers really did | −1.84 ± 0.28 | −2.33 | 0 of 6 |
| Perfect hindsight | +14.4 | +15.2 | 6 of 6 |

- **The FLEX rule is a mistake in the app.** It matters most in superflex: +1.2 points per week in Room Temp IQ, but only about +0.2 in the redraft leagues.
- **The second source is mostly insurance.** On top of the FLEX fix, ESPN's projections added 0.4 points per week overall, but three-quarters of that came from 2021 alone, probably because Sleeper had no projection that year for some players who did play. From 2022 on it added about 0.1, and in the held-back seasons 0.1 ± 0.1.
- **The machine-learning model learned the past.** Its lead disappeared in the held-back seasons.
- **Your own starts scored 1.5 ± 0.5 points per week less** than the simple two-source rule across 214 redraft weeks. Part of that is the rule knowing who was inactive. The rest is an argument for overriding it less often.
- **Late scratches matter more than any model.** Setting a lineup on Friday and never checking again costs 1.1 ± 0.1 points per week.
- **Playing safe or risky by matchup is worthless.** Win-chance estimates were accurate, but the best choice differed from "most projected points" in 12 of 3,764 matchups.

### Follow-up: machine learning that keeps learning, and more nflverse data

The model in the table above was trained once, on 2019–22. I later tested models that retrain before every week, with and without 34 more nflverse inputs: snap share, target and carry share, air yards, efficiency, Next Gen tracking, yards after contact, opponent defense, and work left behind by absent teammates. This covers 3,379 real lineups from 2023–26, averaged over three random seeds.

| Method | Points per week over the plain two-source average |
|---|---|
| Trained once, never updated | 0.0 ± 0.1 |
| Retrained each preseason | +0.2 ± 0.1 |
| Retrained every week | +0.15 ± 0.13 |
| Retrained every week, plus the nflverse inputs | +0.1 ± 0.1 |
| nflverse inputs only, no projections | **−1.2 ± 0.2** |
| Simple weighted average with expert ranks, no machine learning | +0.17 ± 0.08 |

- **Learning during the season added nothing over retraining each preseason:** 0.0 ± 0.1 points per week, and no clear gain from week 10 on either. A week adds about 220 useful player results to more than 15,000 already there, and the projections already reflect that week's news.
- **The nflverse inputs did not improve the weekly model** (−0.1 ± 0.1). Projections appear to include most of what they say.
- **They did not improve preseason projections either.** Over 2021–25, the best model using last year's nflverse numbers ranked players slightly worse (0.593) than a plain average of projection and ADP (0.599). That test is small: 1,222 player-seasons.
- **Not tested:** raw play-by-play, play charting (such as routes and formations), contracts, and draft or combine data. The last two might help with rookies.

### Waivers and rest-of-season value

- The app blends preseason value with points scored so far. Replacing half of the result with a version based on weekly projections **predicted the rest of the season better in 8 of 8 seasons** (rank correlation up 0.04). The players it would pick up scored 0.24 ± 0.09 more points per game.
- Early claims were worth more. A winning claim added about 5 points over the season in weeks 1–4 and under 2 after week 10.
- Bids over 30% of the budget returned about 18 points on average, against 2 to 5 for smaller ones. There were only 48 of them, and a few hits drive the average.
- You make far more moves than others (24 a season against 14) for the same total value.

### Follow-up: machine learning and nflverse data for free agents and trades

The first machine-learning tests scored only lineups and preseason rankings. This one scores the decisions that depend on the rest of the season. It uses 2021–26, with each season predicted from earlier ones. "Simple formula" is the change recommended above: half the app's value, half a version based on weekly projections.

| Points per week gained over the app today | Best free agents available | Trade between two players the app values equally |
|---|---|---|
| **Simple formula** | **+0.3 ± 0.1** (5 of 6 seasons) | **+1.8 ± 0.3** (6 of 6) |
| Machine learning with nflverse data, learning weekly | +0.3 | +1.8 |
| Average of the two | +0.4 | +1.9 |

- **Free agents:** tested on who was really unowned in 16 league-seasons. Machine learning did not beat the simple formula (0.0 ± 0.1). For the same number of adds, it picked players scoring about 0.2 points per week more than the ones managers added, but the simple formula got about half of that.
- **Trades are where nflverse data looks most promising.** When the *simple formula* valued two players equally, the machine-learning model picked the better one 58% of the time, worth about 1 point per week, ahead in 5 or 6 of 6 seasons depending on the random seed. But this week's projection alone gained 0.9, and a model fed scrambled nflverse data gained 0.6. The part that belongs to real nflverse data is about 0.4 to 0.5 ± 0.3, which is not proven.
- **Using it as a second opinion** beat the scrambled version by about 0.2 ± 0.1 per trade. That is a hint, not a result.
- **The trade numbers are a best case.** They cover the 20% of pairs where a method disagreed most, and assume the other manager values players as the app does and says yes.
- **The simple "buy low" rule failed.** Chasing players whose expected points ran ahead of their real points added nothing.

### Chopped

This leans on a simulator with opponents tuned to spend at the pace of your two real seasons. Section 4 checks it against 169 others.

- **Don't hoard.** Waiting until week 8 to spend cost 5 to 7 points of title chance.
- **Don't splurge either.** Bidding 1.5 to 2 times what a typical opponent bids was best (+3 to +5). At three times, the gain was gone.
- **This depends on the room.** If opponents bid about twice as hard, matching them is best. Not hoarding held up either way.
- **Projections do flag who is in danger,** but weakly. The team that was cut had one of the two lowest projections in 13 of 22 weeks.

---

### Dynasty (GDK and Room Temp IQ)

**How I tested it.** I started from the real rosters of 240 superflex dynasty league-seasons (12 teams, 2021–26) and gave one team a trading plan. That team made up to three one-for-one trades a year, or sold or bought its next first- and second-round picks. Every other team only held its players and drafted rookies. Then I played out every season to 2026 and compared title chances with holding.

"Market price" is the dated expert dynasty ranking on the day. Only one possible trade in ten was open to me. In the main test the other manager also had to come out ahead: if I gave up the 40th-ranked player, I got back one ranked 47th to 53rd.

| Plan | Year 1 | Year 2 | Year 3 | Years 4–6 | All years |
|---|---|---|---|---|---|
| **Trade for players the app values more than the market does** | +0.7 ± 0.2 | +1.1 ± 0.4 | +1.6 ± 0.7 | −0.1 ± 1.2 | **+0.8 ± 0.3** |
| **Sell next year's first and second for players** | +0.8 ± 0.2 | +1.6 ± 0.6 | +1.7 ± 0.7 | −0.1 ± 0.9 | **+0.9 ± 0.4** |
| Trade by this year's rankings only | +0.9 ± 0.1 | +0.5 ± 0.3 | +0.2 ± 0.9 | −2.8 ± 0.6 | 0.0 ± 0.5 |
| Buy youth for two years, then win now | −1.7 ± 0.3 | −2.2 ± 0.4 | +1.7 ± 0.6 | +1.8 ± 0.5 | −0.5 ± 0.4 |
| Always buy youth | −1.7 ± 0.3 | −2.2 ± 0.4 | −2.1 ± 0.3 | −1.8 ± 0.8 | −1.8 ± 0.2 |
| Buy picks with players | −1.9 ± 0.4 | −2.7 ± 0.5 | −2.8 ± 0.7 | −3.6 ± 1.0 | −2.8 ± 0.4 |
| Random trades (a check) | −0.8 ± 0.3 | −0.9 ± 0.2 | −1.9 ± 0.5 | −3.8 ± 0.5 | −1.5 ± 0.4 |

Numbers are points of title chance per season. Holding wins 8.3%. The first row uses an age curve fitted only on earlier seasons. The app's own curve was fitted on the test seasons, and gave about the same answer (+0.7 ± 0.5).

- **Price decides everything.** At exact market price the first two plans gain about 2 points a season. If you overpay by twice as much as in the table (giving up the 40th-ranked player for one ranked 56th to 62nd), trading by the app's values loses half a point and selling picks gains only half a point.
- **The app's dynasty player values are good.** At equal market price, the player the app preferred produced more that season and the next, in every season tested. No formula I tried was clearly better.
- **Picks aren't overpriced, just slow.** Over three years, an average first returned about as much as the player it was traded for. But it returned much less in the first season, in 6 of 6 seasons.
- **Picks sell for a steady price.** A first bought a player ranked around 60 to 65 in the superflex dynasty rankings, and a second one around 120 to 135. Your leaguemates pay about that or a little more. Your own August trade in GDK, a 2027 first and Tez Johnson for Derrick Henry (ranked 92nd), was below the usual return.

**What this means for each of your teams**

| | Strong team, like GDK | Weak team, like Room Temp IQ |
|---|---|---|
| Sell future picks | **Yes:** +1.0 ± 0.3 a season | No real gain: +0.2 ± 0.3 |
| Trade by the app's values | **Yes:** +0.7 ± 0.2 | **Yes:** +1.0 ± 0.3 |
| Two-year rebuild | No: −1.9 ± 0.5 | Reasonable: about −0.4 in years 1 and 2, then +2.7 ± 0.5 in year 3 |

For 2027 alone, trading by the app's values is the better plan for Room Temp IQ. A rebuild only makes sense if you're aiming at 2029.

**The app's rookie-pick values need replacing.** They came from a handful of drafts and are mostly noise: pick 1.02 is worth −12, pick 1.08 −54 and pick 1.12 +21. In 635 real rookie drafts, simply using the pick number ordered picks better in 5 of 5 classes (correlation 0.87 against 0.66). The trade screen adds these numbers up, so **giving away a good pick can look like a gain to you.** Replacement values on the app's own scale:

| Pick | 1.01 | 1.02 | 1.03 | 1.04 | 1.06 | 1.08 | 1.10 | 1.12 | 2.03 | 2.06 and later |
|---|---|---|---|---|---|---|---|---|---|---|
| App now | 37 | −12 | 15 | 17 | 8 | −54 | 16 | 21 | −34 | −14 to −80 |
| Should be about | 74 | 70 | 66 | 57 | 34 | 26 | 23 | 21 | 14 | 0 |

Players below replacement have the same problem: throwing one in should count as zero, not as a loss for the side receiving him.

**What this can't tell you:** there are only six seasons, and only three of them inform years 4–6. Rivals never trade with each other. I tested one-for-one deals only, not two-for-one deals, startup drafts or GDK's tight-end bonus. My first version gave the tested team cleaner lineup information than its rivals. The random-trades check exposed that, and I fixed it before producing any number shown here.

## 4. Checking the findings against public leagues

You asked me to look for more leagues. Starting from your 55 leaguemates and moving on to their leaguemates, I found about 7,000 public Sleeper league-seasons and downloaded more than 2,100. Only settings, drafts, rosters, scores and moves were saved. No usernames, manager IDs, league names or chat were kept.

More leagues say more about how **managers** behave. They say little more about **players**, because every league in a season shares the same NFL results.

| Finding | New evidence | Verdict |
|---|---|---|
| Opponents draft close to ADP early and drift later | The model from your 13 drafts beat the app's in 146 of 147 other drafts | **Confirmed** |
| Snake: 50/50 mix beats the app's plan | 437 real drafts, 2019–25: −0.1 ± 1.7 points of title chance, ahead in 4 of 7 seasons | **Not confirmed** |
| Auction: mix, bid 10% under | 27 real auctions, 2021–25: **+5.0 ± 3.0**, ahead in 4 of 5 seasons | **Stronger than before** |
| Auction: paying up for stars | −5.2 ± 1.8, behind in all 5 seasons | **Confirmed: don't** |
| Simple rest-of-season formula finds better free agents | 258 league-seasons: **+0.34 ± 0.06** points per week, ahead in 5 of 5 seasons | **Confirmed** |
| Machine learning or nflverse data improves on it | +0.03 ± 0.08; real nflverse data did worse than scrambled. A fitted formula without either added +0.11 ± 0.04, but nothing when picking as many players as managers did | **Confirmed: no** |
| FLEX by projected points | One-QB leagues: +0.04 ± 0.03. Superflex: **+1.5 ± 0.2** in 42 league-seasons, ahead in 3 of 3 seasons | **Superflex only** |
| Average ESPN with Sleeper | 47,161 lineups: +0.22 ± 0.08 on top of the FLEX fix, though −0.1 in 2026 | **Better than I first said** |
| Chopped: don't hoard | 169 seasons: teams that had spent least by week 4 won 18%, the others about 23% | **Supported,** though this can't prove spending was the cause |

### What changed my mind on the snake draft

In my first tests the mix gained 3 to 4 points. In real drafts it gained nothing. I checked whether my simulated opponents were to blame, and they weren't: real and simulated opponents gave the same answer (−0.3 and +0.3). Scoring explains part of it. In simulation the mix gains about 3.5 points in half-PPR and 0 to 2 in full PPR, and most of these leagues are full PPR. But the half-PPR drafts in the sample also came out near zero (−0.9 and +0.9, each ± 1.5 to 2).

There is one point in its favor. The 2023 projections are damaged and had to be rebuilt from week 1, which may flatter the app's plan. With dated expert rankings instead, the mix gained +2.9 ± 1.9 over 2020–25. So it may help a little, but I no longer recommend it as a priority.

### Auction

- The gain for the mix at 10% under stayed between +4.7 and +8.5 when I changed how much more the real winner would have paid (3%, 8% and 25%).
- Five seasons and 27 auctions is still a small sample, and in your own room the held-back seasons showed no gain. That is why I call it medium confidence.
- When a room pays above its usual price for a player, about 40% of the difference is real knowledge. Don't assume every overpay is a mistake.

### Waiver bids

Losing bids are visible on Sleeper, which I had said might not be possible.

- **Winners overpay.** When at least two teams bid, the winning bid averaged 14% of the budget and the runner-up 6%, so 56% of the money spent wasn't needed.
- **Most good free agents are cheap.** For RBs, WRs and TEs among the best five available at their position who drew any bid, the top bid was 7% of budget or less in a typical case, and close to nothing late in the season. Bidding 17% would have beaten every bid about 9 times in 10, except for speculative pickups in weeks 3 to 5, where that took 26%.

### Trades

I looked at 144 accepted one-for-one trades in 77 leagues. If managers valued players the way a formula does, their trades would look close to even under it. So I compared how uneven the real trades look with how uneven random swaps of the same players would look (0 would be perfectly even, 1 is no better than random).

- **The app today: 0.84. The proposed half-and-half formula: 0.77.** The difference is small but probably real (95% range 0.02 to 0.12), so switching should also make the app's idea of a fair offer a little closer to other managers'.
- **No formula comes close to describing how managers trade.** Weekly projections alone (0.81) were not clearly better than the app. A trade the app calls fair may still look unfair to the other manager.

### Chopped

- The simulator's opponents, tuned on your two seasons, already spend at the pace seen in 169 real ones.
- Projections flag danger better than your two seasons suggested. The cut team had one of the two lowest projections 45% of the time, against 23% by chance, and teams given a 33% risk were cut 41% of the time.
- In the simulator, bidding 1.5 to 2 times a typical opponent is still best (+3 to +5 points). Real leagues agree that hoarding hurts, but show only a small benefit from spending more.

## 5. Replaying 2026 nine ways

Each cell combines a draft with a season-management style. Other teams keep their real picks, moves and scores unless your changed draft took one of their players. Then they get a replacement and their score changes to match. In the auction, I assumed the real winner would have gone about 8% higher on average.

**Waiver policy for the tool and improved styles:** at most two adds a week in the redraft leagues, and only players nobody else held or claimed. In Chopped they can make up to four adds and must outbid the real winner.

Title chances average over random schedules, and playoffs are simulated from regular-season strength. They differ slightly from the table in section 1, which starts from your real seed.

**P-Vegas (auction):** wins out of 26 / playoff chance / title chance

| Draft | Managed as you did | Current tool | Improved |
|---|---|---|---|
| **What you did** | **17 / 100% / 23%** | 16 / 100% / 22% | 16 / 100% / 31% |
| Current tool | 11 / 27% / 3% | 11 / 43% / 5% | 12 / 50% / 6% |
| Improved | 10 / 25% / 2% | 11 / 46% / 6% | 12 / 49% / 7% |

**Boomers (snake):** wins out of 28

| Draft | Managed as you did | Current tool | Improved |
|---|---|---|---|
| **What you did** | **18 / 94% / 20%** | 18 / 95% / 19% | 17 / 83% / 15% |
| Current tool | 18 / 92% / 23% | 17 / 76% / 18% | 19 / 94% / 25% |
| Improved | 17 / 77% / 17% | 16 / 65% / 13% | 18 / 84% / 19% |

**ESPN (snake):** wins out of 14

| Draft | Managed as you did | Current tool | Improved |
|---|---|---|---|
| **What you did** | **8 / 95% / 14%** | 5 / 82% / 11% | 7 / 88% / 14% |
| Current tool | 6 / 76% / 13% | 6 / 83% / 16% | 6 / 84% / 17% |
| Improved | 7 / 87% / 20% | 7 / 91% / 25% | 7 / 90% / 24% |

**Chopped:** weeks survived / chance of winning

| Draft | Managed as you did | Current tool | Improved |
|---|---|---|---|
| **What you did** | **7 / 0%** | 7 / 0% | 10 / 0% |
| Current tool | 6.8 / 5% | 7.0 / 10% | 8.0 / 16% |
| Improved | 6.5 / 5% | 6.3 / 5% | 6.9 / 8% |

**What this shows:**

- **Your P-Vegas auction beat both models by a wide margin.** Changing the assumed extra bid from 3% to 25% did not change that.
- **In Boomers the current tool's draft came out slightly ahead of the improved one.** The players it reached for happened to do well in 2026. Over eight earlier seasons it was the other way round in 7.
- **Improved management beat the current tool's management in 7 of the 9 redraft comparisons** on points per week, by 0.3 to 4 points.
- **The replay treats your seat fairly.** An "average opponent" placed in it scored about the league average.

This is one season with a wide spread of outcomes. It illustrates the models; it doesn't test them.

---

## 6. Data sources

| Source | Measured result | Verdict |
|---|---|---|
| **ESPN weekly projections** (free) | +0.4 points per week on top of the FLEX fix in your leagues (+0.1 on held-back seasons), +0.2 ± 0.1 in 258 new league-seasons | **Add** |
| Public Sleeper leagues (free) | Settled or overturned several findings | **Use for research,** not in the app |
| **The room's own ADP** (free, already in the app) | No clear snake gain in other leagues' drafts | **Use the right format.** The app always uses half-PPR, even for ESPN's full PPR and superflex |
| Weekly projections for rest-of-season value (free) | Better in 8 of 8 seasons | **Use** |
| FantasyPros expert rankings | No gain in drafts, +0.1 to +0.2 per week in lineups | Skip |
| Vegas game lines (free) | +0.05 points per week | Skip |
| nflverse usage, expected points, Next Gen and charting stats (free) | No gain on top of projections for lineups, free agents or preseason; 1.2 points per week worse instead of them. A possible small gain for trades | Skip as a projection input, except as a trade experiment. **Keep using** its schedule, injury reports and results |
| Opponent matchup ratings | +0.03 points per week | Skip |
| Injury history | No reliable gain in drafts | Skip, as the app already concluded |
| Fantasy Football Calculator ADP (free) | Worse than the room's own ADP | Backup only |
| Betting player props (paid) | Not tested | Optional, see below |

**Player props** are the one paid source I'd consider. [The Odds API](https://the-odds-api.com/) lists plans from $30 a month for 20,000 credits and $59 for 100,000, with [historical props from May 2023](https://the-odds-api.com/historical-odds-data/). By my estimate one $59 month would cover a backtest of the 2023–25 seasons, five markets, one snapshot per game. I'd expect little: on held-back seasons, every signal I added on top of two projection sources gained 0.2 points per week or less.

**Licenses:** the [expected-points data](https://github.com/ffverse/ffopportunity) is shared under CC BY-SA 4.0. I couldn't confirm terms for the FantasyPros rankings that [DynastyProcess](https://github.com/dynastyprocess/data) republishes, so I have not put any raw data in the repository. This matters only if the app is ever distributed.

### What others have found (read, not measured)

I read search summaries of these, not the full papers.

- Fantasy Football Analytics found that [averaging several projection sources beat every single source](https://www.r-bloggers.com/2016/03/who-has-the-best-fantasy-football-projections-2016-update/), and that [weighting sources by past accuracy added nothing](https://www.r-bloggers.com/2017/03/who-has-the-best-fantasy-football-projections-2017-update/). My results point the same way, but the gain was too small to confirm.
- [Becker and Sun (2016)](https://econpapers.repec.org/RePEc:bpj:jqsprt:v:12:y:2016:i:1:p:17-30:n:1) optimize the draft and weekly lineups together and report promising results. I found no published test showing it beats ADP.
- [Lee and Liu (2022)](https://doi.org/10.1017/s1930297500008901) found that drafters are swayed by the pick just before theirs. My opponent model doesn't include that.
- Guillotine-league guides [advise saving FAAB](https://www.fantasylife.com/articles/guillotine-leagues/how-to-manage-your-faab-in-guillotine-league-fantasy-football). My simulator agrees with avoiding splurges but not with long waits. I found no published data either way.

---

## 7. Roadmap

This is the evidence for each change. The build order and progress are in the [roadmap](../roadmap.md).

**Ready before the August 2027 drafts**

| # | Change | Gain (range) | Confidence | Data needed | Effort | Files |
|---|---|---|---|---|---|---|
| 1 | Snake board and plan rank by 50% our value, 50% room ADP, minus half the cost of waiting. Set replacement level halfway into the bench | 0 to +4 title points | Low; try it as an option, not the default | Already in the app | Medium | `engine/market.py`, `engine/snake_plan.py`, `engine/replacement.py`, `api/board.py`, `api/app.py` |
| 2 | Use ADP in the league's own format | Included in 1; no clear gain alone | High (it's a bug) | Already in the app | Small | `api/app.py` line 1010 |
| 3 | Opponent model: spread that grows through the draft, plus roster needs | 0 to +0.5 on top of 1 | Medium | Fitted values are in the [research README](../../scripts/research/README.md) | Small | `engine/market.py`, `engine/snake_plan.py` |
| 4 | Fix the 2026 bye weeks: 30 of 32 are wrong. Load them from the schedule instead | Display only | High | Free schedule file | Small | `domain/constants.py` |
| 5 | **Auction: price at a 50/50 mix of our value and this room's usual price, and suggest bids 10% under it** | +2 to +5 title points (−1 to +11) | Medium | Past P-Vegas auctions | Medium | `engine/auction.py`, `api/board.py` |

**Ready before week 1**

| # | Change | Gain (range) | Confidence | Data needed | Effort | Files |
|---|---|---|---|---|---|---|
| 6 | Fill superflex and FLEX by projected points | +1 to +2 points a week in superflex, about 0 to +0.2 in one-QB leagues | High | None | Small | `engine/weekly_lineup.py` |
| 7 | Average ESPN's weekly projections with Sleeper's | About +0.2 points a week, more if Sleeper has gaps | Medium | ESPN's public player feed | Medium | `ingest/espn/`, `ingest/projections.py`, `engine/weekly_lineup.py` |
| 8 | Alert you before kickoff if a starter is inactive | Up to +1.1 points a week, only if you'd have missed it | High | Injury status near kickoff | Medium | `api/app.py`, `engine/weekly_lineup.py` |
| 9 | Blend weekly projections into rest-of-season value, for waivers and trade targets | +0.3 points a week per pickup, up to +1.8 per good trade | High on direction, low on size | Same as 7 | Medium | `engine/ros_value.py` |
| 10 | Chopped: show each team's risk of being cut, and warn when you're hoarding FAAB | Teams that hoarded won less often in 169 real seasons (18% against 23%), which may not be cause and effect | Low to medium | Already in the app | Medium | New screen |

**Dynasty, any time before the 2027 trading season**

| # | Change | Gain (range) | Confidence | Data needed | Effort | Files |
|---|---|---|---|---|---|---|
| 11 | Replace the rookie-pick values with the smooth table in section 3 | Stops bad advice on pick trades; not converted to title chance | High (the current numbers are noise) | None | Small | `domain/constants.py`, `engine/pick_value.py` |
| 12 | In trades, count below-replacement players and picks as zero, never negative | Same | High | None | Small | `engine/trade_value.py`, `engine/trade_targets.py` |
| 13 | Show each player's dynasty market rank beside the app's value, and point out players the app likes more than the market | About +1 title point a season (0 to +2), if you don't overpay | Medium | Free dated expert rankings; check their terms first | Medium | `engine/trade_targets.py`, `api/app.py` |

**Worth an experiment, not a feature yet:** a machine-learning trade score using nflverse data, run quietly beside the simple formula in 2027 and compared at the end of the season.

**Don't build:** stars-first bidding, a machine-learning lineup model (at best +0.2 points a week, no better than a simple weighted average), safe-or-risky lineup advice, matchup or Vegas adjustments, durability in drafts, nomination strategy, or drafting from expert rankings.

**One defect I checked that needs no fix:** the app counts an 18-week season as 18 games. That makes rest-of-season totals run high, but it doesn't change the order of players.

### What the app should record next season

These can't be recovered later, and each one limited this research:

1. **Preseason projections and ADP on the day of each draft,** from both sources. ESPN overwrites its file.
2. **Weekly projections twice a week:** Friday, and an hour before kickoff. This would finally separate skill from knowing who was inactive.
3. **What the app recommended and what you did,** for every pick, bid, lineup and claim.
4. **Every auction bid, not just the winner,** if Sleeper's live feed shows them. This is still the biggest unknown in the auction.
5. **Losing FAAB bids.** Sleeper shows them, so the app could suggest bids from what it really takes to win.

I archived this season's perishable files, but the archive (about 190 MB) sits only in this worktree's git-ignored `data/research/raw` folder. The public-league files sit there too. **All of it disappears if the worktree is removed,** so copy it somewhere permanent.

---

## 8. Trying to disprove these findings

| Finding | How I attacked it | Result |
|---|---|---|
| Snake: mixing in ADP helps | Dropped the best season; rebuilt it on dated expert rankings; made opponents half to four times as random; simulated worlds where only projections or only the market is right; then replayed it in 437 real drafts from other leagues | **Did not survive.** It gained nothing in other leagues' drafts. Before that it had passed: between +1.7 and +5.1 in every version that used the room's ADP. **It failed with another site's ADP.** ESPN's held-back seasons are positive but weak, and the change lost ground in some years (most in Boomers in 2020 and ESPN in 2023) |
| Lineups: FLEX by projected points | Dropped the best season; redraft leagues only; shuffled the labels, which should show nothing | **Survived only for superflex** (section 4). In your leagues it was ahead in all six seasons, +0.30 without the best one, about zero with shuffled labels |
| Lineups: a second projection source | Dropped the best season; measured it on top of the FLEX fix | **Failed at first, then supported** by +0.2 in 258 new league-seasons. One season (2021) made three-quarters of the gain |
| Dynasty: trade by the app's values; sell future picks | Honest age curve; worse prices; 90% of trades refused; dropped 2023; half PPR; early against late seasons; other leagues and random draws | **Survived** at up to about 15% over market price, ahead in every version. **Failed** at 30% for trading by the app's values |
| 2026 was mostly luck | Changed how much regular-season strength carries over; shuffled schedules | **Survived** for the playoff teams. It never applied to Room Temp IQ |
| Auction: mix and bid 10% under | Clean rerun, held-back seasons | **Mixed.** It gained in other leagues' auctions, but in your room the gain on held-back seasons fell from +1.2 in my first run to 0.0 |

**A bug I found by rerunning:** tied players were sorted in a random order, so numbers changed slightly between runs. Three runs gave the Boomers snake gain as +3.3, +3.4 and +3.9. I fixed it, added a test and reran everything from an empty cache. Every number here comes from that final run, except the alternative auction assumptions in section 5 and the stronger-bidding Chopped test in section 3, which are separate checks, and the two machine-learning follow-ups in section 3, the dynasty tests in section 3 and the public-league check in section 4, which I added afterwards.

## 9. What I still don't know

- **How well the auction idea works in P-Vegas.** Other rooms support it, but your own held-back seasons don't yet.
- **How well ESPN's old projections reflect what was known on draft day.** Next year's snapshots would answer it.
- **How much of your P-Vegas auction was skill.** It beat both models easily in 2026, but your five earlier auctions there landed between 2.4 points a week below the median team and 3.7 above.
- **Whether the snake mix helps at all.** Tests disagree, and only more seasons can settle it.
- **Dynasty beyond simple trades.** Two-for-one deals, startup drafts and tight-end bonuses are untested, and six seasons can't say much about what happens after year 3.
