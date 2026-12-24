# Record the season (package D): design

Approved by the user on 2026-12-23, with two decisions added that day: it runs on the Home Assistant device, and there is an export to download to a computer.

## Why

The research in `docs/research/optimizer-research-report.md` was limited by data that no longer exists: what each source projected on draft day, what it projected before the inactives were known, and what the app advised at the time. This package saves those things as they happen, so next winter's questions can be answered. The deadline is the first August 2027 draft.

## Goals

1. Season projections and ADP from Sleeper and ESPN, for the day of every draft.
2. Weekly projections from both on Friday, and about an hour before every kickoff time.
3. What the app advised and what the user did, for picks, auction prices, lineups and claims.
4. The high bids in Sleeper auctions while the user's board is open.
5. Every team's waiver bids, won or lost, with the reason for a loss.
6. One download holding all of it, plus the four existing ledgers, with no logins or member identities.

## Non-goals

- No change to advice, values or the four ledgers. No averaging: each source is saved separately.
- No Windows scheduled task. The user chose Home Assistant.
- No trade suggestions (the trade ledger already keeps every completed trade).
- No copy of final lineups or final scores. Sleeper keeps those permanently.
- Nothing that needs a Sleeper login. Sleeper's full bid list does, so it is out.

## Anti-goals

- Slowing down or breaking a draft. A recorder failure is logged and the page still loads.
- A gap that looks like data. Later numbers never stand in for a missed snapshot.

## Constraints

- Package C owns `api/app.py`, `ingest/projections.py`, `ingest/sleeper/` and `ingest/espn/`. This package adds `src/ffdo/recorder/` and its tests, and only calls code in those places.
- The repository is public. Recordings stay in `data/recordings.sqlite`, which the existing `*.sqlite` ignore rule covers.
- Tests never touch the network or the real `data/` folder.

## Approaches considered for the trigger

| Option | Trade-off |
|---|---|
| **Home Assistant device (picked)** | Always on |
| Scheduled task on the PC | An hour before 102 kickoffs in 2026 the PC was awake for 22, asleep for 27, and showed no sign of running for 53 |
| Only while the app is open | The lineup page was opened in 8 of 16 weeks |

## How it works

**One hook.** `recorder.install(app, ...)` wraps the app. When a real server starts, it starts a loop that checks every five minutes what is due. It also sees responses on their way to the browser, so it saves advice exactly as shown. Tests that call the app without starting a server record nothing.

**Snapshots run in a separate process** (`python -m ffdo.recorder`). That keeps a large download from holding memory in the app, and lets the recorder ask the app's own `/lineup` and `/waivers` pages for advice with the four ledgers pointed at a temporary folder. The scorecard's "first time you looked" meaning therefore does not change.

### What is saved, and when (all times UTC)

| Record | When | Window |
|---|---|---|
| Season projections and ADP, both sources | Daily, August 1 until the season's first game day | 16:00 to 16:00 the next day, so a US evening draft falls inside its own day |
| The same | The first time a board is opened for an unfinished draft on a given day | Straight away |
| Weekly projections, both sources, with injury status, plus the lineup page for each league | Friday | 17:00 to 05:00 Saturday |
| The same | Each separate kickoff time | From 60 minutes before until kickoff |
| Waiver advice for each league, and all processed claims for this week and last | Every evening in the season | 02:00 to 11:00. The user's leagues process claims from about 11:00 |
| Draft board advice (undrafted players, plan, prices, which team is yours) | The first board shown at each number of picks made on each recording day, mock drafts included. The day counts because ESPN's number stays 0 during the draft | While the board is open |
| Final picks | When the draft completes, even if the page was closed | Retried until saved |
| High bid, who holds it, who has passed | Every second while the draft is on, else every 10 seconds, when it changes | Until two minutes after the board was last polled |
| Lineup and waiver pages the user opens | When the content differs from the last copy | – |
| League settings (the fields of `leagues.json`), mock drafts included | When they differ from the last copy | – |

Kickoff times come from ESPN's public scoreboard, because Sleeper's schedule has dates only. The last good copy is reused if the scoreboard is down.

### When something goes wrong

- Each source is saved on its own. If one is down, the other is kept and the failed one is retried until the window closes: every five minutes before a kickoff, every 30 minutes in longer windows.
- When a window closes without a copy, that part is marked **missed**. It is never filled in later.
- Windows from before the recorder was first started are not reported as missed.
- A failure that can't be noted in the file, as on a full disk, is kept in memory and shown on `/recordings` until the same thing works again, for at most 14 days. The page also names damaged files that were set aside, and shows how many bids of each auction were saved.
- After a snapshot run that crashed or timed out, the next one waits 30 minutes. While a draft board has been open in the last 10 minutes, runs wait too. Neither holds back a run with a window that closes within an hour, and the draft-day snapshot never waits.
- A saved time that lies in the future counts as out of date, because the device's clock can be wrong after a restart.

### Storage

One SQLite file, `data/recordings.sqlite`. Payloads are compressed JSON, and identical payloads are stored once. Estimated size is about 50 MB a season.

Every payload is cleaned before it is written: user IDs, owner IDs, display and team names, and anything shaped like ESPN's SWID are removed. Teams are identified by roster or draft slot number.

### Export

`/recordings` is a small page showing what was saved, what was missed, the file size, and a **Download** button. The download is a zip:

- `recordings.sqlite`: a consistent copy, safe to take while recording.
- `ledgers/*.jsonl`: the four existing ledgers, because the computer's copy of the app does not sync with Home Assistant.
- `leagues.json`: scoring, roster slots, format and budget for each league. No names, user IDs or logins.
- `README.txt`: what each record is and how to read it in Python.

On the computer it should go in `data/research/`, which git ignores. `python -m ffdo.recorder export <file>` does the same from a terminal.

## Known limits

- ESPN does not publish picks during a draft, so its board advice is saved without live picks. Final picks are filled in afterwards.
- Auction bids less than a second apart can be missed, and so can all bids while the board is closed.
- The last hour of lineup changes is not recorded here. Sleeper keeps the final lineup.
- The download page has no login, like the rest of the app.

## Needed outside this package

1. **`api/app.py`, after C merges:** one import, and one `recorder.install(...)` line in `create_app`.
2. **`ingest/projections.py` (package C):** 2027 in `SEASON_START`. Without it no 2027 draft board loads, so there is no advice to record.
3. **`config.yaml`:** a higher `version`, or Home Assistant will not offer the update.

## Done when

A replayed mock draft, using the committed 22 August 2026 snapshot, saves that day's projections and ADP from both sources, the advice before each pick and the final picks, and all of it can be read back from an export. The real thing also needs the three items above.
