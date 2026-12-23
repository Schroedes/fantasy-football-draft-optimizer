# One Source of Player Values Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every screen gets rest-of-season values and weekly projections from the same two functions, covering all players, with age in dynasty leagues and ESPN averaged with Sleeper.

**Architecture:** A new `src/ffdo/api/player_values.py` wraps `engine.ros_value.roster_value` and replaces the nine direct calls in `api/app.py`. A closure in `create_app()` replaces the four weekly-projection fetches. ESPN's weekly feed gets its own reader; averaging is a pure function in `ingest/projections.py`.

**Tech Stack:** Python 3.12, FastAPI, httpx, pytest.

**Spec:** `docs/superpowers/specs/2026-12-23-one-source-of-player-values-design.md`

## Global Constraints

- Change only: `src/ffdo/api/app.py`, `src/ffdo/api/player_values.py` (new), `src/ffdo/ingest/projections.py`, `src/ffdo/ingest/espn/`, `src/ffdo/ingest/sleeper/`, their tests, `docs/roadmap.md`, `README.md`. If another file seems necessary, stop and report it.
- Never change `src/ffdo/engine/` or `src/ffdo/api/store.py` (another package owns the store).
- Failing test first. One commit per task.
- Tests never touch the network or `data/ffdo.db`.
- Run tests with `uv run pytest tests`, never a bare `uv run pytest`. For speed, run `tests/api` and the rest at the same time.
- The repo is public: no usernames, league names, member IDs or credentials in code, tests or commits.
- Commit messages end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- Existing test expectations may change only where the spec says a number should move. State each one and why in the report.

## Review Focus

1. ESPN is slow, not down: the page must load within about 10 seconds and not wait again for 15 minutes. (Task 4)
2. ESPN returns an odd payload (no `players`, a player without `stats`, a non-dict): treated as ESPN being down or that player being skipped, never a crash. (Task 4)
3. Past-season stats are down in a dynasty league: trade, waiver and home pages still load, still using age. (Task 3)
4. A rostered player has no season projection: he is left out as today, with no error. (Task 2)
5. Sleeper's stats feed is down all day: pages load at normal speed after the first try. (Task 5)
6. ESPN projects 0 for a player Sleeper still projects: Sleeper's number is used, not half of it. (Task 4)

---

### Task 1: Shared helpers, no change in behavior

**Files:** Create `src/ffdo/api/player_values.py`, `tests/api/test_player_values.py`. Modify `src/ffdo/api/app.py`.

**Interfaces:**
- Produces: `rest_of_season_values(lg, player_ids: Iterable[str], *, season_proj, profiles, actuals, through_week: int, history=None) -> dict[str, ValuedPlayer]` in `player_values.py`. It calls `ros_value.roster_value` with `resolved_format=lg.resolved_format`, `weeks_played=through_week`, `season_weeks=SEASON_LENGTH.get(lg.season, 18)`, `history=history`, and `age_curve=DYNASTY_AGE_CURVE if history is not None else None`.
- Produces: closure `_weekly_projections(sleeper, nfl) -> dict[str, WeeklyProjection]` in `create_app()`, wrapping `_weekly_proj_cache_for(nfl.season, nfl.week).get(...)`.

- [ ] **Step 1: Write failing tests** in `tests/api/test_player_values.py`: for a redraft league, and for a dynasty league with and without `history`, assert the result equals a direct `ros_value.roster_value(...)` call with the arguments listed above. Reuse the `_tracked` fixture from `tests/api/test_season_endpoint.py` for the league.
- [ ] **Step 2: Run them.** `uv run pytest tests/api/test_player_values.py -q` fails: module not found.
- [ ] **Step 3: Implement both helpers** and replace all nine `ros_value_mod.roster_value(` calls and all four weekly fetches in `app.py`. Call the helper as `player_values_mod.rest_of_season_values(...)` and have it look up `roster_value` as a module attribute, because existing tests monkeypatch `ffdo.engine.ros_value.roster_value`. Keep each caller's current player ids.
- [ ] **Step 4: Verify.** `grep -c "roster_value(" src/ffdo/api/app.py` prints 0, `grep -c "weekly_projections_mod.fetch" src/ffdo/api/app.py` prints 1, and all tests pass with no existing test edited.
- [ ] **Step 5: Commit** "Put player values and weekly projections behind one helper each".

### Task 2: Value the whole league and its free agents on every screen

**Files:** Modify `src/ffdo/api/player_values.py`, `src/ffdo/api/app.py`. Test: `tests/api/test_player_values.py`, `tests/api/test_home_summary_endpoint.py`, `tests/api/test_waiver_endpoint.py`.

**Interfaces:**
- Produces: `rest_of_season_values(lg, *, season_proj, profiles, actuals, through_week, history=None)`. `player_ids` is gone: it values every key of `season_proj`.

- [ ] **Step 1: Write failing tests.**
  - Unit: two teams' players plus a free agent in `season_proj` are all in the result; a player with a profile but no projection is absent, with no error.
  - Same value everywhere: in one Sleeper league fixture holding a free agent, a player's `value` from `/trade-builder` equals his value in the `/season` roster list (both floored at 0). Capture the `valued` mapping passed to `waiver_value.recommend_adds` by wrapping it with monkeypatch for `/waivers` and `/home-summary`, and assert both mappings hold the same VOR for every player.
  - Home page: a taxi or reserve player is never passed to `recommend_adds` as a drop candidate.
  - Remove the `xfail` marker from `test_home_summary_reports_a_real_waiver_add_flag_for_a_faab_league`.
- [ ] **Step 2: Run them** and confirm each fails for the expected reason.
- [ ] **Step 3: Implement.** Delete the `all_pids` variables that only fed this helper; keep those still used for `weekly_value` or `history_for`. In `get_home_summary` pass `waiver_value_mod.droppable_player_ids(you)` to `recommend_adds`. Correct any comment that describes the old player pools, including in `_waivers_espn`.
- [ ] **Step 4: Run all tests.** They pass with no `xfail` left.
- [ ] **Step 5: Commit** "Value every player against the whole league on every screen".

### Task 3: Age and injury history in every dynasty value

**Files:** Modify `src/ffdo/api/player_values.py`, `src/ffdo/api/app.py`. Test: `tests/api/test_player_values.py`, `tests/api/test_trade_endpoints.py`, `tests/api/test_season_endpoint.py`.

**Interfaces:**
- Produces: `rest_of_season_values(lg, *, season_proj, profiles, actuals, through_week, season_stats=None)`, where `season_stats` maps a past season to `{player_id: SeasonStatLine}`. For dynasty it always passes `age_curve=DYNASTY_AGE_CURVE`, and `history=player_history.history_for(season_proj, season_stats)` when `season_stats` is given. For other formats both stay `None`.
- Produces: closure `_past_season_stats(sleeper, lg)` in `create_app()`: `None` unless dynasty; otherwise fetches 2021 up to `lg.season - 1` through `_player_history_cache_for`. On `httpx.HTTPError` or `RuntimeError` it logs a warning and returns `None`.

- [ ] **Step 1: Write failing tests.**
  - Unit: in dynasty without `season_stats`, a 22-year-old WR is worth more than a 30-year-old WR with identical projections and actuals. In redraft the two are equal.
  - Endpoint: for a dynasty league, `/trade-builder` and `/season` give every one of your players the same value. Use players of different ages, with past-season stats in the fixture.
  - Outage: when `/stats/nfl/regular/` raises `RuntimeError`, `/trade-builder`, `/waivers`, `/home-summary` and `/season` all return 200.
- [ ] **Step 2: Run them** and confirm they fail.
- [ ] **Step 3: Implement**, calling `_past_season_stats` while the Sleeper client is still open in every place that values players, including the ESPN branches. Remove the two copies of that fetch in the season view. If an existing test expects a 502 when past-season stats fail, change it to the spec's behavior.
- [ ] **Step 4: Run all tests.** They pass.
- [ ] **Step 5: Commit** "Use the age curve in every dynasty value".

### Task 4: Average ESPN's weekly projections with Sleeper's

**Files:** Create `src/ffdo/ingest/espn/weekly_projections.py`, `tests/ingest/espn/test_weekly_projections.py`. Modify `src/ffdo/ingest/projections.py`, `src/ffdo/api/app.py`, `tests/api/conftest.py`, `docs/roadmap.md`, `README.md`. Test: `tests/ingest/test_projections.py`, `tests/api/test_lineup_endpoint.py`.

**Interfaces:**
- Produces, in `ingest/espn/weekly_projections.py`:
  - `STAT_KEYS: dict[int, str] = {3: "pass_yd", 4: "pass_td", 19: "pass_2pt", 20: "pass_int", 24: "rush_yd", 25: "rush_td", 26: "rush_2pt", 42: "rec_yd", 43: "rec_td", 44: "rec_2pt", 53: "rec", 72: "fum_lost", 212: "rush_fd", 213: "rec_fd"}`
  - `fetch(season: int, week: int, *, deadline_seconds: float = 10.0, transport: httpx.BaseTransport | None = None) -> list[dict]`: the `players` list. One attempt, streamed, raising `httpx.TimeoutException` once the total time passes the deadline. Raises `RuntimeError` if the payload has no `players` list.
  - `parse(raw, season, week, *, espn_id_index, profiles) -> dict[str, WeeklyProjection]`, keyed by Sleeper id.
- Produces, in `ingest/projections.py`: `average_weekly(sleeper: Mapping[str, WeeklyProjection], espn: Mapping[str, WeeklyProjection], *, stat_keys: Collection[str]) -> dict[str, WeeklyProjection]`.
- Changes: `_weekly_projections(sleeper, nfl, *, espn_id_index, profiles)`, with the averaging inside the cached loader.

Request (checked live on 2026-12-23, no login needed): `{BASE}/seasons/{season}/segments/0/leaguedefaults/3?scoringPeriodId={week}&view=kona_player_info`, with headers `User-Agent: _USER_AGENT` from `espn/client.py` and `X-Fantasy-Filter: {"players": {"filterSlotIds": {"value": [0, 2, 4, 6]}, "limit": 1500, "sortPercOwned": {"sortPriority": 1, "sortAsc": false}}}`. Send no cookie. Each entry holds a `player` object with `id`, `fullName`, `defaultPositionId`, `proTeamId` and `stats`. The weekly projection is the `stats` row where `statSourceId == 1`, `statSplitTypeId == 1`, `seasonId == season` and `scoringPeriodId == week`; its own `stats` maps string ids to numbers.

- [ ] **Step 1: Write failing reader tests** using `httpx.MockTransport` and hand-written payloads: the URL, week, filter header and absence of a `Cookie` header; only the matching `stats` row is read (include a season row, an actual row and another week's row); ids map to Sleeper through `espn_id_index`, and by name and position through `crosswalk.build`; a kicker is skipped; a player without `stats` is skipped; a payload without `players` raises `RuntimeError`; a body that trickles in past a short `deadline_seconds` raises `httpx.TimeoutException`.
- [ ] **Step 2: Write failing averaging tests** in `tests/ingest/test_projections.py`:
  - Sleeper `{"rec": 6, "rec_yd": 80, "bonus_rec_te": 6}` and ESPN `{"rec": 4, "rec_yd": 60, "rec_td": 0.5}` give `{"rec": 5, "rec_yd": 70, "rec_td": 0.25, "bonus_rec_te": 6}`.
  - Only in Sleeper: unchanged. Only in ESPN: ESPN's stats.
  - ESPN all zeros: Sleeper unchanged. Sleeper all zeros in `stat_keys`: ESPN's stats.
  - A kicker or defense, which ESPN's reader never returns: unchanged.
- [ ] **Step 3: Write failing endpoint tests** in `tests/api/test_lineup_endpoint.py`: a starter whose average is lower than a bench player's triggers a swap that Sleeper alone would not; with ESPN down the lineup equals today's and a second request does not call ESPN again; with Sleeper's weekly feed raising but ESPN up, `/lineup` returns 200; with both down it returns 502. Add an autouse fixture to `tests/api/conftest.py` that makes `ffdo.ingest.espn.weekly_projections.fetch` raise `httpx.ConnectError`, like `_no_live_schedule_fetch`.
- [ ] **Step 4: Run them** and confirm they fail.
- [ ] **Step 5: Implement.** In the loader, catch `(httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError, AttributeError)` from ESPN's fetch and parse, and `(httpx.HTTPError, RuntimeError)` from Sleeper's. Log a warning naming the source that failed. Re-raise Sleeper's error when both fail.
- [ ] **Step 6: Docs.** Tick package C in `docs/roadmap.md`. In `README.md`, in the paragraph about the Lineup tab, add: "Weekly projections for quarterbacks, running backs, receivers and tight ends average Sleeper's and ESPN's; if one is down, the other is used." Correct code comments that say no ESPN projection source exists.
- [ ] **Step 7: Run all tests.** They pass.
- [ ] **Step 8: Commit** "Average ESPN's weekly projections with Sleeper's".

### Task 5: Count every player's points so far

**Files:** Modify `src/ffdo/ingest/sleeper/historical_weekly_stats.py`, `src/ffdo/api/app.py`. Test: `tests/ingest/sleeper/test_historical_weekly_stats.py`, `tests/api/test_player_values.py`.

**Interfaces:**
- Produces: `season_to_date(sleeper, season: int, through_week: int) -> dict[str, dict[str, float]]` in `historical_weekly_stats.py`: each player's stats summed over weeks 1 to `through_week`, using the existing `fetch`.
- Produces: closure `_points_so_far(lg, through_week: int, league_points: dict[str, float]) -> dict[str, float]` in `create_app()`. It scores `season_to_date` with `score_stats(stats, lg.scoring_settings)`. Sleeper league: `{**league_points, **scored}`. ESPN league: `{**scored, **league_points}`. With `through_week` 0 it returns `league_points` without a request.
- The stats are cached for an hour per `(lg.season, through_week)`. On a cache miss the closure opens and closes its own `SleeperClient`, because the ESPN pages learn the week only after closing theirs.
- A failure (`httpx.HTTPError` or `RuntimeError`) in this fetch or in `_past_season_stats` logs a warning and is remembered for 15 minutes: until then the page neither requests that data nor logs again.

- [ ] **Step 1: Write failing tests.**
  - Reader: two weeks of stats sum per player and per stat; a player in only one week is included; `through_week` 0 makes no request.
  - Sleeper league, week 10: two free agents have equal projections, one with weekly stats and one without. On `/waivers`, the mapping passed to `recommend_adds` values the productive one higher in a dynasty league.
  - A rostered player whose league points cover only weeks 8 and 9 gets the points from all nine weeks. A player missing from the weekly stats keeps his league points.
  - ESPN league: a rostered player keeps ESPN's points when the scored stats differ; a free agent gets the scored points.
  - Outage: with `/stats/nfl/regular/` raising, every page that values players returns 200, and a second request makes no further call to those URLs. After 15 minutes (use the cache's injectable clock) it tries again.
- [ ] **Step 2: Run them** and confirm they fail.
- [ ] **Step 3: Implement**, using `_points_so_far` at every place that passes `actuals` to `rest_of_season_values`. Leave the scorecard endpoint as it is.
- [ ] **Step 4: Run all tests.** They pass.
- [ ] **Step 5: Commit** "Count every player's points so far, not only rostered ones".
