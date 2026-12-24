# Record the Season Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Save projections, ADP, advice, picks and bids as they happen, and let the user download them.

**Architecture:** A new package, `src/ffdo/recorder/`, wraps the FastAPI app with one ASGI middleware. A loop started with the server checks what is due and runs snapshots in a child process (`python -m ffdo.recorder run`). Everything goes in one SQLite file.

**Tech Stack:** Python 3.12, stdlib `sqlite3`/`zlib`/`threading`, `httpx`, Starlette ASGI. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-23-record-season-design.md`

## Global Constraints

- Create files only under `src/ffdo/recorder/` and `tests/recorder/`. Never edit `src/ffdo/api/app.py`, `src/ffdo/ingest/**`, `config.yaml` or anything else; stop and report if you need to.
- Tests never touch the network or the repository's `data/` folder. Use `tmp_path`. Run `uv run pytest tests` (never a bare `uv run pytest`).
- Failing test first. All datetimes are timezone-aware UTC; `zoneinfo` is unavailable on Windows here, so don't use it.
- Close every SQLite connection (`contextlib.closing`); on Windows an open handle blocks deleting the file.
- Never save a user ID, owner ID, display name, team name, username or SWID. Never print or log a credential.
- Fixtures use invented IDs and names only. The repository is public.
- Match the repo's style: `from __future__ import annotations`, frozen slotted dataclasses, short docstrings that say why.
- End commit messages with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`. Never push.

## Review Focus

1. A source answers 200 with no projections (2027 does this today): not saved as a snapshot, and retried. (Task 2, Task 3)
2. The device restarts in the middle of a window or a draft: work resumes, nothing is saved twice, final picks still arrive. (Task 3, Task 5)
3. The recordings file is damaged, as SD cards do: it is set aside and recording continues in a new file. (Task 1)
4. A kickoff is moved, or is still a placeholder: the new time is used, and the old one is neither captured nor reported missed. (Task 2, Task 3)
5. The recorder fails while a page is loading: the page is delivered unchanged. (Task 7)

---

### Task 1: Store and cleaning

**Files:** Create `src/ffdo/recorder/__init__.py` (docstring only), `scrub.py`, `store.py`; test `tests/recorder/__init__.py`, `test_store.py`.

**Interfaces — produces:**

```python
# scrub.py
def scrub(value: Any) -> Any            # new object; input untouched

# store.py
RECORDINGS_PATH = Path("data") / "recordings.sqlite"

@dataclass(frozen=True, slots=True)
class Recording:
    kind: str; slot: str; source: str; league_key: str
    season: int | None; week: int | None; captured_at: str; payload: Any

@dataclass(frozen=True, slots=True)
class Problem:
    kind: str; slot: str; source: str; league_key: str
    status: str; detail: str; updated_at: str      # status: "failed" | "missed"

class RecordingStore:
    def __init__(self, path: Path = RECORDINGS_PATH) -> None
    started_at: datetime                            # property; first time this file was created
    def save(self, kind, slot, source, payload, *, season=None, week=None,
             league_key="", captured_at: datetime | None = None) -> bool
    def has(self, kind, slot, source, league_key="") -> bool
    def load(self, kind=None, *, slot=None, source=None, league_key=None,
             season=None, week=None) -> list[Recording]          # oldest first
    def latest(self, kind, source, league_key="") -> Recording | None
    def index(self, limit: int | None = None) -> list[Recording] # newest first, payload=None
    def note(self, kind, slot, source, league_key, status, detail, *, at: datetime | None = None) -> None
    def problem(self, kind, slot, source, league_key="") -> Problem | None
    def problems(self) -> list[Problem]                          # newest first
    def cache_put(self, key: str, value: Any, *, at: datetime | None = None) -> None
    def cache_get(self, key: str) -> tuple[Any, datetime] | None
    def add_bid(self, draft_id: str, *, player_id, amount, offering_slot,
                nominating_slot, passed_slots, seen_at: datetime) -> None
    def bids(self, draft_id: str | None = None) -> list[dict]    # those columns, oldest first
    def backup(self, dest: Path) -> None                         # sqlite3 backup API
```

Rules: `(kind, slot, source, league_key)` is unique, and the first save wins (`save` returns False otherwise). `save` scrubs, then deletes any problem row for that key. Payloads are `zlib`-compressed compact JSON in their own table keyed by sha256 of the uncompressed JSON, so identical payloads are stored once. `note` upserts, but never replaces "missed" with "failed" and does nothing if the recording exists. Connection timeout 30 s. If opening raises `sqlite3.DatabaseError` for a file that is not a database or is malformed, rename it to `recordings.corrupt-<YYYYMMDDTHHMMSS>.sqlite` beside it and start a new one; an `OperationalError` such as "locked" must not trigger that.

`scrub` drops these keys at any depth: `user_id, owner_id, co_owners, picked_by, creator, creators, consenter_ids, offering_user_id, nominating_user_id, display_name, username, team_name, via_team_name, avatar, swid, SWID, espn_s2, members, owners, primaryOwner, memberId`. It replaces any GUID in a string, with or without braces, with `removed`. Tuples become lists; dict keys become strings.

- [ ] **Step 1: Write failing tests** in `test_store.py`:
  - `test_save_then_load_returns_the_payload`: save `{"a": [1, 2.5, None]}`; load gives an equal payload, season, week and `captured_at`.
  - `test_first_save_wins`: second save returns False; payload is the first.
  - `test_identical_payloads_are_stored_once`: same payload under two slots; the payload table has 1 row, `load` returns 2.
  - `test_saving_clears_an_earlier_failure` and `test_missed_is_not_downgraded_to_failed`.
  - `test_reopening_keeps_started_at_and_data`.
  - `test_damaged_file_is_set_aside_and_recording_continues`: write `b"not a database" * 100`; `save` returns True and exactly one `recordings.corrupt-*.sqlite` exists.
  - `test_locked_file_is_not_treated_as_damaged`: hold `BEGIN EXCLUSIVE` in another connection, store built with a short timeout (add a keyword `timeout: float = 30.0`); `save` raises `sqlite3.OperationalError` and no corrupt file appears.
  - `test_saved_payload_has_no_identities`: payload with each dropped key and `"note": "by {01234567-89AB-CDEF-0123-456789ABCDEF}"`; the loaded JSON contains none of the values, and `"name": "Test Player"` survives.
  - `test_bids_round_trip_in_order`, `test_backup_is_readable`, `test_cache_round_trip`.
- [ ] **Step 2:** `uv run pytest tests/recorder -q` fails on import.
- [ ] **Step 3:** Implement both files.
- [ ] **Step 4:** Tests pass, then `uv run pytest tests -q` passes.
- [ ] **Step 5:** Commit "Add the recordings store".

---

### Task 2: Sources

**Files:** Create `src/ffdo/recorder/sources.py`; test `tests/recorder/test_sources.py`.

**Interfaces — produces:**

```python
class EmptySourceError(RuntimeError): ...

def fetch_json(url: str, headers: dict[str, str] | None = None) -> Any   # tests patch this
def nfl_state() -> dict          # {"season": int, "week": int, "season_type": str, "season_start_date": str | None}
def kickoffs(season: int, week: int) -> list[datetime]     # distinct, sorted, UTC
def sleeper_season(season: int) -> dict
def sleeper_week(season: int, week: int) -> dict
def espn_season(season: int) -> dict
def espn_week(season: int, week: int) -> dict
def draft(draft_id: str) -> dict            # raw draft object, cache-busted URL
def draft_picks(draft_id: str) -> list[dict]
def claims(league_id: str, weeks: list[int]) -> dict       # {"weeks": {"15": [...]}}
```

Details:
- `fetch_json`: `httpx.Client(timeout=30)` with `ffdo.ingest.http.get_json_with_retry(..., max_attempts=3, sleep=time.sleep)`. No cookies ever.
- Sleeper URLs: `ffdo.ingest.client.V1` and `PROJECTIONS`, with the query string used in `ffdo/ingest/sleeper/weekly_projections.py`. Drafts append `?_=<uuid4 hex>`, because Sleeper's CDN caches for 30 s.
- ESPN URL: `{ffdo.ingest.espn.client.BASE}/seasons/{season}/segments/0/leaguedefaults/3?view=kona_player_info`, plus `&scoringPeriodId={week}` for a week. Headers: that module's `_USER_AGENT`, and `X-Fantasy-Filter` = `{"players": {"filterSlotIds": {"value": [0,2,4,6,16,17]}, "limit": 2000, "sortPercOwned": {"sortPriority": 1, "sortAsc": false}, "filterStatsForExternalIds": {"value": [E]}}}`, where E is `season`, or `int(f"{season}{week}")` with the week unpadded (week 1 of 2026 is `20261`).
- Kickoffs: `https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?seasontype=2&week={week}&dates={season}`; `events[].date` looks like `2026-09-13T17:00Z`. Skip an event whose `competitions[0].timeValid` is False.
- Player rows. Sleeper: `id, name, pos, team, opp, injury, updated, stats` (every numeric stat, ADP included; leave out ADP values of 999). ESPN: `id, name, pos` (defaultPositionId), `pro_team, injury, ownership` (`averageDraftPosition, auctionValueAverage, percentOwned, percentStarted`), `ranks` (per rank type: `rank, auctionValue`), `points` (appliedTotal), `stats`. Every result is `{"players": [...]}`.
- ESPN projection row: `statSourceId == 1`, `seasonId == season`, and `statSplitTypeId == 0` for a season, or `statSplitTypeId == 1` with `scoringPeriodId == week`.
- Season results keep players with a projection or a real ADP/rank. Weekly results keep players with a projection. A Sleeper projection means a stat other than `gp` and `adp_*`.
- Raise `EmptySourceError` when nobody in the result has a projection, or the body has the wrong shape.
- `claims`: from `/league/{id}/transactions/{week}`, type `waiver` only, keeping `transaction_id, status, roster_ids, adds, drops, bid` (settings.waiver_bid), `seq`, `reason` (metadata.notes), `created, status_updated`.

- [ ] **Step 1: Write failing tests**, patching `sources.fetch_json` with canned bodies and recording URLs and headers:
  - `test_sleeper_season_keeps_stats_and_real_adp`: `adp_ppr: 12.3` kept, `adp_std: 999.0` gone, `pass_yd` kept, a player with only `gp` and 999s left out.
  - `test_unpublished_sleeper_season_is_an_empty_source`: every row has only `gp` and 999s; raises.
  - `test_sleeper_week_keeps_injury_status`.
  - `test_espn_week_picks_the_matching_projection`: rows for other weeks and actuals are present; `points == 19.2`. The header filter contains `202616`, and the request has no `Cookie`.
  - `test_espn_week_one_filter_is_unpadded`: `20261`.
  - `test_espn_season_keeps_adp_ranks_and_auction_value`.
  - `test_espn_without_projections_is_an_empty_source`; `test_wrong_shape_is_an_empty_source` for `{}` and `None`.
  - `test_kickoffs_are_distinct_sorted_and_skip_placeholders`.
  - `test_claims_keep_losing_bids_and_the_reason`: a failed and a complete claim plus a trade; 2 rows, `creator` absent.
  - `test_draft_requests_are_not_cached`: two calls give different URLs.
- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** All tests pass. **Step 5:** Commit "Read projections, kickoffs and bids for the recorder".

---

### Task 3: Schedule and runner

**Files:** Create `src/ffdo/recorder/schedule.py`, `runner.py`; test `test_schedule.py`, `test_runner.py`.

**Interfaces — consumes** Tasks 1 and 2, `ffdo.domain.models.TrackedLeague`. **Produces:**

```python
# schedule.py (pure)
@dataclass(frozen=True, slots=True)
class Slot:
    kind: str            # "season" | "weekly" | "evening"
    name: str
    opens: datetime
    closes: datetime
    season: int
    week: int | None

def recording_day(now: datetime) -> date                      # (now - 16 h).date()
def current_week(now: datetime, state: dict) -> int | None    # None outside the regular season
def slots(now: datetime, state: dict, kickoffs: dict[int, list[datetime]]) -> list[Slot]

# runner.py
@dataclass(frozen=True, slots=True)
class Job:
    kind: str; slot: Slot; source: str; league_key: str

Advise = Callable[[list[tuple[str, str]]], dict[tuple[str, str], Any]]   # (league_key, page) -> body or Exception

def check(store: RecordingStore, leagues: Sequence[TrackedLeague], now: datetime) -> list[Job]
def run(store, leagues, jobs: Sequence[Job], *, advise: Advise, now: Callable[[], datetime]) -> int   # number saved
def snapshot_for_draft(store, league: TrackedLeague, now: datetime) -> int
```

Schedule rules:
- Season: for `now.year`, from August 1 up to, not including, `season_start_date` if its year matches, else September 15. Slot `season:YYYY-MM-DD` opens 16:00 and closes 16:00 the next day. Return the last 14 days and today. These don't depend on `state["season"]`, which may lag.
- `current_week`: `state["week"]` when `season_type == "regular"` and it is 1 to 18; also 1 when `season_type != "regular"` and `now` is within the 8 days before `season_start_date`; else None. The season is `state["season"]`.
- Weekly, for the current week and the one before it: `weekly:{season}:w{week:02d}:fri` opens on the last Friday 17:00 at or before that week's last kickoff and closes 12 hours later. For each kickoff, `weekly:{season}:w{week:02d}:{kickoff:%Y-%m-%dT%H:%MZ}` opens 60 minutes before and closes at kickoff. No kickoffs known means no slots.
- Evening, in the regular season, for the last 7 days: `evening:YYYY-MM-DD` (date it opens) from 02:00 to 11:00.

Job rules:
- Active leagues: not mock, `season` equals the slot's season, `roster_id` not None. Don't filter on `draft_status`; it can be stale.
- `season` gives kind `season_projections`, sources `sleeper` and `espn`. `weekly` gives `weekly_projections` from both, then `lineup` from `app` per league. `evening` gives `waivers` from `app` per league, then `claims` from `sleeper` per league whose provider is `sleeper` (current week and the one before, never week 0).
- `check` reads state and kickoffs through the store's cache: refetch when older than an hour; when a fetch fails, use the cached copy if it is under 3 days old for state, or any age for kickoffs. With no usable state, still return season jobs from the date alone.
- `check` marks a job "missed" when its slot has closed, nothing was saved, `slot.opens >= store.started_at`, and for a league job `league.tracked_at <= slot.opens`.
- `check` returns open, unsaved jobs, leaving out one that failed recently: 5 minutes for slots up to an hour long, 30 minutes for longer ones.
- `run` saves projections before advice. It skips a job whose slot has closed by `now()`, so late numbers are never saved. Any exception from one job becomes `note(..., "failed", ...)` with only the exception's type name plus HTTP status if there is one, and the others continue. Advice pages are asked for in one `advise` call.
- `snapshot_for_draft` saves both sources as `season_projections` under `draft:{draft_id}:{recording_day}`, skipping any it already has.

- [ ] **Step 1: Write failing schedule tests**: evening draft at `2027-08-15T01:00Z` falls in `season:2027-08-14`; no season slot on or after a `2027-09-09` start; season slots exist in August 2027 even with `state["season"] == 2026`; 2026 week 16 kickoffs give Friday `2026-12-25T17:00Z` and one slot per kickoff; a Tuesday `01:15Z` last kickoff still picks that week's Friday; week 1 applies 3 days before the start while `season_type` is `"pre"`; nothing in week 18's place when its kickoffs are unknown; no slots at all when `season_type == "post"`.
- [ ] **Step 2: Write failing runner tests**, patching `sources` functions:
  - `test_open_kickoff_window_yields_both_sources_and_each_league`
  - `test_run_saves_everything_and_a_second_check_is_empty`
  - `test_one_source_down_keeps_the_other_and_is_retried_after_five_minutes`
  - `test_empty_source_is_retried_not_saved`
  - `test_closed_window_is_marked_missed_and_never_filled`: `check` after kickoff returns nothing for it; `run` given the stale job saves nothing.
  - `test_windows_before_first_start_are_not_missed`; `test_newly_tracked_league_has_no_missed_history`
  - `test_moved_kickoff_uses_the_new_time_without_a_miss`
  - `test_restart_mid_window_resumes_without_duplicates`: new store object on the same file.
  - `test_scoreboard_down_uses_the_last_known_kickoffs`; `test_state_down_in_august_still_records_the_season_snapshot`
  - `test_failure_note_has_no_url_or_message_text`
  - `test_draft_snapshot_is_once_per_recording_day`
- [ ] **Step 3:** They fail. **Step 4:** Implement. **Step 5:** All tests pass. **Step 6:** Commit "Work out what to record and when".

---

### Task 4: Advice pages and command line

**Files:** Create `src/ffdo/recorder/advice.py`, `__main__.py`; test `test_advice.py`, `test_cli.py`.

**Interfaces — produces:**

```python
# advice.py
def fetch_pages(requests: list[tuple[str, str]]) -> dict[tuple[str, str], Any]   # an Advise; page is "lineup" or "waivers"
# __main__.py
def main(argv: list[str] | None = None) -> int     # run | draft <league_key> | status | export <file>
```

`fetch_pages` imports `ffdo.api.app` inside the function. It points `_LINEUP_LEDGER`, `_TRADE_LEDGER`, `_WAIVER_LEDGER` and `_DRAFT_PICK_LEDGER` at files in a temporary folder, restores them in `finally`, and raises `AttributeError` if one no longer exists. It calls `GET /api/leagues/{quoted key}/{page}` on `app_mod.app` through `httpx.ASGITransport(raise_app_exceptions=False)` in one `asyncio.run`, one after another so the app's caches are shared. A non-200 becomes a `RuntimeError(f"status {code}")` value in the result.

`main` uses `LeagueStore(Path("data") / "ffdo.db")` and `RECORDINGS_PATH`, both read when called. `run` = `check` then `run`. `status` prints counts by kind, the last save and any problems. `export` calls `export.build_export` (Task 6), imported inside that branch. Exit codes: 0, or 2 for bad usage.

- [ ] **Step 1: Write failing tests:** pages come back for two leagues with the app's endpoints replaced by a small FastAPI app patched in as `app_mod.app`; a 502 becomes an exception value while the other league succeeds; the real ledger objects are back afterwards, and were not the ones used during the call; `test_every_ledger_the_app_uses_is_redirected` finds every `_*_LEDGER` attribute on `app_mod` and checks each is replaced, so a fifth ledger can't slip by; a league key with `:` survives quoting; CLI `run` in a `monkeypatch.chdir(tmp_path)` with sources patched saves, `status` prints the count, bad usage returns 2.
- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** All tests pass. **Step 5:** Commit "Record the app's own advice".

---

### Task 5: Drafts and bids

**Files:** Create `src/ffdo/recorder/drafts.py`; test `test_drafts.py`.

**Interfaces — produces:**

```python
def save_board(store, league: TrackedLeague, body: dict, now: datetime) -> bool
def is_complete(body: dict) -> bool
def finish_draft(store, league_key: str, draft_id: str, season: int, now: datetime, *, espn_credential) -> bool
def finish_drafts(store, now: datetime, *, espn_credential) -> None

class BidWatcher:
    def __init__(self, store, draft_id: str, *, interval: float = 1.0, idle_seconds: float = 120.0,
                 clock: Callable[[], float] = time.monotonic) -> None
    def touch(self) -> None
    def poll_once(self) -> bool     # False when the draft is complete or the board has gone quiet
    def run(self, stop: threading.Event) -> None
```

`espn_credential` is `Callable[[], ProviderCredential | None]`.

- `save_board` ignores a body without `format` or with `draft_status == "complete"`. Kind `draft_board`, slot `{draft_id}:{recording_day}:{picks_made}`, source `app`. The payload is the body without `rosters` and `history`, with only players whose `drafted` is false, plus `your_roster_id`.
- `finish_draft` saves kind `draft_picks`, slot `{draft_id}`, only when the draft is complete. Sleeper and mock (source `sleeper`): `{"draft": {type, status, season, start_time, last_picked, settings, slot_to_roster_id, scoring_type}, "picks": [{pick_no, round, draft_slot, roster_id, player_id, amount, is_keeper}]}`. ESPN (source `espn`): `EspnClient` with `?view=mSettings&view=mDraftDetail` as in `get_board`, when `draftDetail.drafted`; picks `{pick_no, round, roster_id (teamId), espn_player_id, amount (bidAmount), is_keeper (keeper)}`, skipping `playerId` -1.
- `finish_drafts` covers each draft with a `draft_board` recording and no `draft_picks`, using only the stored `league_key` (`provider:id:season`), so a mock the user has since removed is still finished. Give up after 14 days from the first board: note it "missed". A failure is noted "failed" and retried no more than every 30 minutes.
- `BidWatcher.poll_once` reads `metadata` (`nominated_player_id, highest_offer, offering_slot, nominating_slot, passed_slots`) and calls `add_bid` only when the values changed and there is a nominated player. A failed fetch is not the end of the watch.

- [ ] **Step 1: Write failing tests:** boards at picks 0, 0, 1 save two rows, the first one of each; no `rosters`, `history` or team name in the payload; a complete or minimal body saves nothing; final picks for a mock whose league no longer exists; unfinished draft saves nothing and is not a problem; ESPN picks skip placeholders and the credential is in no stored byte; giving up after 14 days; bids `1, 1, 5, 7` store three rows with the slot of each; a new nomination at the same price stores a row; one failing fetch then success continues; the watch ends after 120 quiet seconds (fake clock) and when `status == "complete"`.
- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** All tests pass. **Step 5:** Commit "Record drafts and auction bids".

---

### Task 6: Export

**Files:** Create `src/ffdo/recorder/export.py`; test `test_export.py`.

**Interfaces — produces:** `def build_export(recordings: Path, leagues_db: Path, dest: Path) -> None`

- The zip holds `recordings.sqlite` (through `RecordingStore.backup`), `ledgers/{lineup_recommendation,trade_record,draft_pick_record,waiver_record}.jsonl`, `leagues.json` and `README.txt`.
- Open `leagues_db` read-only (`file:...?mode=ro`, `uri=True`, path from `Path.resolve().as_uri()`). A missing file or table gives an empty file, never an error, and never creates the database.
- `leagues.json` keeps only `league_key, provider, season, format, format_override, draft_type, draft_id, num_teams, budget, rounds, roster_positions, scoring_settings, roster_id, is_mock`, with the JSON columns decoded. Ledger rows go through `scrub`.
- Write to a temporary file beside `dest`, then `os.replace`.
- `README.txt` says what each kind means, that times are UTC, that a source is never filled in late, to keep it in `data/research/` because git ignores that folder, and shows `RecordingStore(Path("recordings.sqlite")).load("weekly_projections", season=2027, week=1)`.

- [ ] **Step 1: Write failing tests:** the zip has exactly those 7 members; the inner database loads the saved recording; ledgers round-trip; no trace of the seeded username, SWID, `espn_s2`, user ID or league name in any member, including inside decompressed payloads; works with neither database present and creates neither; a failure partway leaves no `dest`.
- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** All tests pass. **Step 5:** Commit "Add the recordings export".

---

### Task 7: The hook, loop and page

**Files:** Create `src/ffdo/recorder/web.py`; modify `src/ffdo/recorder/__init__.py` to export `install`; test `test_web.py`.

**Interfaces — produces:**

```python
def install(app: FastAPI, leagues: Callable[[], LeagueStore], *,
            path: Path = RECORDINGS_PATH, leagues_db: Path = Path("data") / "ffdo.db",
            check_every: float = 300.0,
            spawn: Callable[[list[str]], bool] = run_child) -> Recorder
def run_child(args: list[str]) -> bool    # subprocess.run([sys.executable, "-m", "ffdo.recorder", *args], timeout=900)
class Recorder:
    running: bool
    store: RecordingStore                  # created on first use, not by install
    def start(self) -> None
    def stop(self) -> None
    def observe(self, league_key: str, page: str, body: bytes) -> None   # queues; never blocks or raises
    def tick(self) -> None                 # one loop pass
    def drain(self) -> None                # test helper: wait until the queue is empty
```

- `install` adds one pure ASGI middleware with `app.add_middleware`. (Checked: it sees `lifespan` scopes and runs ahead of the static mount.) It starts the recorder after `lifespan.startup.complete` is sent and stops it when the lifespan ends. With no lifespan, as in `TestClient(app)` without `with`, nothing is recorded and no file is created.
- For `GET ^/api/leagues/([^/]+)/(board|board/live|lineup|waivers)$` while running, pass each message on unchanged, keep a copy of the body, and on a 200 call `observe`. Everything the recorder does is in `try/except Exception` with a logged warning.
- The queue holds 100; when full, drop and log. One worker thread handles it:
  - `board`: complete means `finish_draft`; else `save_board`, and `spawn(["draft", league_key])` on its own thread when this recording day's draft snapshot is missing, at most every 5 minutes per draft.
  - `board/live` and `board`: for a Sleeper or mock auction, start or touch one `BidWatcher` thread per draft.
  - `lineup` and `waivers`: save as kind `{page}_seen`, slot = timestamp to the microsecond, source `app`, only when it differs from the latest one for that league. Skip mock leagues.
- `tick`: `check`; `spawn(["run"])` if there are jobs; save changed league settings; `finish_drafts`. `spawn` returns whether it succeeded. A run waits for 30 minutes after a failed one, and while a board was seen in the last 10 minutes, unless a due job's window closes within an hour. The loop runs `tick`, then waits `check_every` or stop; an exception never ends it.
- `GET /recordings`: an HTML page (`Cache-Control: no-store`) with whether the recorder is running, the time of the last save, the file size, a **Download** link to `/api/recordings/export`, missed and failed items, failures kept in memory, damaged files that were set aside, the bids saved per auction, and the last 50 recordings. Escape every value. `<link rel="stylesheet" href="/app.css">`; it must read well at 375 px. With no file yet it says "Nothing recorded yet." and creates none.
- `GET /api/recordings/export`: builds the zip off the event loop in a temporary folder that is removed after sending; filename `ffdo-recordings-YYYY-MM-DD.zip`.

- [ ] **Step 1: Write failing tests** against a small FastAPI app with fake `board`, `lineup` and `waivers` routes, and `spawn` recording its arguments:
  - `test_nothing_is_recorded_without_a_running_server` (no file created)
  - `test_responses_are_unchanged`: status, headers and bytes match an unwrapped app, for a streamed and a normal response.
  - `test_board_is_recorded_and_asks_for_a_draft_day_snapshot_once`
  - `test_recorder_failure_does_not_affect_the_page`: a store that raises, and a corrupt JSON body.
  - `test_same_lineup_twice_is_saved_once_and_a_change_is_saved`
  - `test_auction_board_starts_one_bid_watcher`; `test_snake_and_espn_boards_start_none`
  - `test_tick_spawns_only_when_something_is_due`; `test_loop_survives_a_failing_tick`
  - `test_page_lists_saved_and_missed_and_escapes`; `test_page_with_no_file`
  - `test_export_downloads_a_zip_and_cleans_up`
  - `test_real_app_accepts_the_hook`: `create_app()` + `install` + `/healthz`, `/recordings` and `/` all answer 200.
- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** All tests pass. **Step 5:** Commit "Hook the recorder into the running app".

---

### Task 8: Replay a mock draft

**Files:** Test `tests/recorder/test_mock_draft_replay.py`.

- [ ] **Step 1:** Write `test_mock_draft_day_can_be_read_back`: `create_app()` + `install` in `with TestClient(app)`, a tracked `sleeper-mock` snake league for 2026, `ffdo.ingest.client.SleeperClient` faked to serve players and projections from `ffdo.ingest.snapshot.load` ("players_nfl", "projections_2026") and an invented 4-team mock draft that gains a pick per poll and then completes, `sources.fetch_json` serving the same data plus an invented ESPN pool, and `spawn` calling `recorder.__main__.main` in-process. Then build an export and, reading only from it, assert: `season_projections` from `sleeper` and `espn` for that draft and day, with a real Sleeper ADP and an ESPN ADP; a `draft_board` for every number of picks made, each with a non-empty `snake_plan` and no drafted players; `draft_picks` equal to the invented picks.
- [ ] **Step 2:** A second test, same shape, for a mock auction: the bids seen are in the export with amounts and slots.
- [ ] **Step 3:** Fix only defects these reveal in `src/ffdo/recorder/`. All tests pass.
- [ ] **Step 4:** Commit "Replay a mock draft through the recorder".

---

## After the tasks (controller)

1. Whole-branch review by a fresh reviewer.
2. Live check in a scratch folder with a copied database, never the real one: run the weekly, evening and season jobs against the real sources, and time and size them. Delete the copy.
3. Leave `docs/roadmap.md` unticked. The box depends on the `app.py` hook:

```python
from ffdo import recorder                 # with the other imports

    # in create_app(), just before the static mounts
    recorder.install(app, lambda: _STORE)
```
