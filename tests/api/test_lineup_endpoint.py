"""`GET /api/leagues/{league_key}/lineup` -- this week's optimal-lineup diff."""

import json
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api.app import create_app
from ffdo.api.lineup_ledger import LineupLedger
from ffdo.api.store import LeagueStore
from ffdo.domain.models import ProviderCredential
from ffdo.ingest.client import PROJECTIONS, V1
from tests.api.test_app import _recording_espn_client
from tests.api.test_season_endpoint import _PLAYERS, _ROSTERS, _STATE, _USERS, _tracked

SCHEDULE = "https://api.sleeper.app/schedule/nfl/regular"

_WEEKLY_PROJ = [
    {"player_id": "p_qb", "stats": {"pass_yd": 260.0, "pass_td": 2.0}},
    {"player_id": "p_rb", "stats": {"rush_yd": 90.0, "rush_td": 1.0, "rec": 3.0, "rec_yd": 20.0}},
    {"player_id": "p_wr", "stats": {"rec": 7.0, "rec_yd": 95.0, "rec_td": 1.0}},
    {"player_id": "p_rb2", "stats": {"rush_yd": 60.0, "rush_td": 0.0, "rec": 2.0, "rec_yd": 15.0}},
]
# p_qb -> AAA (unlocked), p_rb -> BBB (locked), p_wr -> CCC (unlocked),
# p_rb2 -> DDD (locked) -- see _PLAYERS in test_season_endpoint for team assignment.
_SCHEDULE_2026 = [
    {"status": "pre_game", "date": "2026-11-15", "home": "AAA", "away": "CCC",
     "week": 10, "game_id": "1"},
    {"status": "complete", "date": "2026-11-12", "home": "BBB", "away": "DDD",
     "week": 10, "game_id": "2"},
]


def _recording_client(extra=None):
    resp = {
        f"{V1}/state/nfl": _STATE,
        f"{V1}/league/L1/rosters": _ROSTERS,
        f"{V1}/league/L1/users": _USERS,
        f"{V1}/players/nfl": _PLAYERS,
        f"{PROJECTIONS}/2026/10": _WEEKLY_PROJ,
        f"{SCHEDULE}/2026": _SCHEDULE_2026,
        f"{V1}/stats/nfl/regular/": {},   # no weekly stats
    }
    resp.update(extra or {})

    class _C:
        def __init__(self, *a, **k): pass
        def get_json(self, url, *a, **k):
            for key, val in resp.items():
                if key in url:
                    return val
            return []
        def close(self): pass
    return _C


def _seed(monkeypatch, tmp_path, tracked, extra=None):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(tracked)
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(tmp_path / "ffdo.db"))
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _recording_client(extra))


_ESPN_LINEUP_LEAGUE_RAW = {
    "status": {"currentMatchupPeriod": 10},
    "settings": {"scheduleSettings": {"matchupPeriodCount": 14}},
    "teams": [
        {"id": 1, "name": "You Team",
         "record": {"overall": {"wins": 5, "losses": 2, "ties": 0,
                                "pointsFor": 800.0, "pointsAgainst": 700.0}},
         "roster": {"entries": [
             {"playerId": 9001, "lineupSlotId": 0,
              "playerPoolEntry": {"player": {"stats": []}}},   # QB
             {"playerId": 9002, "lineupSlotId": 2,
              "playerPoolEntry": {"player": {"stats": []}}},   # RB
             {"playerId": 9003, "lineupSlotId": 4,
              "playerPoolEntry": {"player": {"stats": []}}},   # WR
         ]}},
        {"id": 2, "name": "Them Team",
         "record": {"overall": {"wins": 2, "losses": 5, "ties": 0,
                                "pointsFor": 500.0, "pointsAgainst": 600.0}},
         "roster": {"entries": [
             {"playerId": 9004, "lineupSlotId": 2,
              "playerPoolEntry": {"player": {"stats": []}}},   # RB
         ]}},
    ],
}
_ESPN_LINEUP_PLAYER_POOL_RAW = [
    {"id": 9001, "fullName": "Q B", "defaultPositionId": 1, "proTeamId": 1},
    {"id": 9002, "fullName": "R B", "defaultPositionId": 2, "proTeamId": 2},
    {"id": 9003, "fullName": "W R", "defaultPositionId": 3, "proTeamId": 3},
    {"id": 9004, "fullName": "R B2", "defaultPositionId": 2, "proTeamId": 4},
]


def test_lineup_espn_builds_a_real_recommendation_from_crosswalked_rosters(monkeypatch, tmp_path):
    """The lineup endpoint produces a real recommendation for an ESPN
    league by crosswalking its roster onto the provider-agnostic weekly
    projections and Sleeper's schedule feed -- confirms the full ESPN wiring
    end to end, not just that it no longer 400s."""
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked(
        league_key="espn:E1:2026", provider="espn", provider_league_id="E1", roster_id=1))
    store.put_credential(ProviderCredential("espn", "{SWID}", "s2value", "{SWID}", "t"))
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(tmp_path / "ffdo.db"))
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _recording_client())
    FakeEspn, _calls = _recording_espn_client({
        "seasons/2026/players": _ESPN_LINEUP_PLAYER_POOL_RAW,
        "leagues/E1": _ESPN_LINEUP_LEAGUE_RAW,
    })
    monkeypatch.setattr("ffdo.ingest.espn.client.EspnClient", FakeEspn)

    res = TestClient(create_app()).get("/api/leagues/espn:E1:2026/lineup")
    assert res.status_code == 200
    body = res.json()
    assert body["nfl_week"] == {"season": 2026, "week": 10}
    # starting_slots for _tracked()'s default roster_positions is
    # ("QB", "RB", "WR", "FLEX") -- 4 rows, same as the Sleeper shape test.
    assert len(body["diff"]) == 4
    qb_row = next(d for d in body["diff"] if d["slot_label"] == "QB")
    assert qb_row["current"]["name"] == "Q B"
    assert body["ledger"] is not None


def test_lineup_espn_400s_without_a_stored_credential(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked(
        league_key="espn:E1:2026", provider="espn", provider_league_id="E1", roster_id=1))
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(tmp_path / "ffdo.db"))

    res = TestClient(create_app()).get("/api/leagues/espn:E1:2026/lineup")
    assert res.status_code == 400
    assert "Connect ESPN" in res.json()["detail"]


def test_lineup_payload_is_well_formed(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked())
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    assert res.status_code == 200
    body = res.json()

    assert body["nfl_week"] == {"season": 2026, "week": 10}
    # starting_slots for _tracked()'s default roster_positions ("QB","RB","WR","FLEX","BN","BN")
    # is ("QB","RB","WR","FLEX") -- 4 rows.
    assert len(body["diff"]) == 4
    assert body["week_locked"] is False   # AAA/CCC are still pre_game
    assert body["ledger"]["followed"] is None
    assert "recorded_at" in body["ledger"]


def test_lineup_flags_a_swap_when_a_better_unlocked_bench_option_exists(monkeypatch, tmp_path):
    # The base fixture's roster 1 has no bench depth (all 3 rostered
    # players are already starting, FLEX sits empty with nothing to fill
    # it). This test adds two bench WRs (team AAA, still pre_game --
    # unlocked): p_wr2, projected worse than the current WR starter
    # (p_wr) but still worth starting, and p_wr3, projected worse still.
    #
    # p_wr3 exists purely to give `engine.vor.compute` a genuine
    # replacement level to measure against: with only two WRs in the pool
    # (p_wr, p_wr2) and this league's `num_teams=2`, the league-wide
    # replacement-level simulation (`engine.replacement.replacement_levels`,
    # run with `iterations=num_teams`) fully consumes a 2-deep position
    # pool, which pins the *worse* of the two at VOR 0 by construction --
    # there is no room for a genuine, positive-VOR "better bench option"
    # to exist with only 2 players at a position. A 3rd, clearly-worse
    # player breaks that tie so p_wr2's VOR is real and positive.
    #
    # p_wr2 must also rank BELOW the current starter p_wr: `optimal_slots`
    # fills the dedicated WR slot from the top of the WR pool first, so a
    # bench WR that outscores the current starter would take the
    # DEDICATED WR slot outright (displacing p_wr to FLEX or off the
    # lineup), not the empty FLEX slot this test is about.
    extended_players = {**_PLAYERS, "p_wr2": {
        "first_name": "W", "last_name": "R2", "position": "WR", "team": "AAA",
        "age": 23, "years_exp": 1, "active": True,
    }, "p_wr3": {
        "first_name": "W", "last_name": "R3", "position": "WR", "team": "AAA",
        "age": 30, "years_exp": 8, "active": True,
    }}
    custom_rosters = [
        {"roster_id": 1, "owner_id": "U1",
         "players": ["p_qb", "p_rb", "p_wr", "p_wr2", "p_wr3"],
         "starters": ["p_qb", "p_rb", "p_wr", "0"],
         "settings": {"wins": 6, "losses": 3, "fpts": 1284, "fpts_decimal": 0,
                      "fpts_against": 1244, "fpts_against_decimal": 0}},
    ]
    extended_proj = _WEEKLY_PROJ + [
        {"player_id": "p_wr2", "stats": {"rec": 5.0, "rec_yd": 60.0, "rec_td": 0.0}},
        {"player_id": "p_wr3", "stats": {"rec": 1.0, "rec_yd": 5.0, "rec_td": 0.0}},
    ]
    _seed(monkeypatch, tmp_path, _tracked(), extra={
        f"{V1}/league/L1/rosters": custom_rosters,
        f"{V1}/players/nfl": extended_players,
        f"{PROJECTIONS}/2026/10": extended_proj,
    })
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    body = res.json()
    flex_row = next(d for d in body["diff"] if d["slot_label"] == "FLEX")
    assert flex_row["status"] == "suggested_swap"
    assert flex_row["optimal"]["player_id"] == "p_wr2"
    assert flex_row["delta"] > 0


def test_lineup_missed_row_when_current_starters_team_already_locked(monkeypatch, tmp_path):
    # p_rb (roster 1's current RB starter) plays for BBB, which is
    # "complete" in _SCHEDULE_2026 -- locked. Add a 4th player, p_rb3
    # (team AAA, still pre_game), projected much better than p_rb, so
    # `optimal_slots` picks p_rb3 for the dedicated RB slot. Since the
    # CURRENT starter's (p_rb's) team already locked, this must read as
    # "missed", not "suggested_swap" -- the user can no longer bench p_rb.
    # No FLEX in this league: with one open, p_rb3 could simply go there
    # (see the next test).
    extended_players = {**_PLAYERS, "p_rb3": {
        "first_name": "R", "last_name": "B3", "position": "RB", "team": "AAA",
        "age": 22, "years_exp": 0, "active": True,
    }}
    custom_rosters = [
        {"roster_id": 1, "owner_id": "U1",
         "players": ["p_qb", "p_rb", "p_wr", "p_rb3"],
         "starters": ["p_qb", "p_rb", "p_wr"],
         "settings": {"wins": 6, "losses": 3, "fpts": 1284, "fpts_decimal": 0,
                      "fpts_against": 1244, "fpts_against_decimal": 0}},
    ]
    extended_proj = _WEEKLY_PROJ + [
        {"player_id": "p_rb3", "stats": {"rush_yd": 200.0, "rush_td": 2.0}},
    ]
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra={
        f"{V1}/league/L1/rosters": custom_rosters,
        f"{V1}/players/nfl": extended_players,
        f"{PROJECTIONS}/2026/10": extended_proj,
    })
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    body = res.json()
    rb_row = next(d for d in body["diff"] if d["slot_label"] == "RB")
    assert rb_row["status"] == "missed"
    assert rb_row["current"]["player_id"] == "p_rb"
    assert rb_row["optimal"]["player_id"] == "p_rb3"


def test_lineup_uses_an_open_flex_when_the_starter_ahead_of_him_is_locked(monkeypatch, tmp_path):
    # Same locked p_rb and better p_rb3, but FLEX is empty: nobody has to
    # be benched, so the upgrade is still available.
    extended_players = {**_PLAYERS, "p_rb3": {
        "first_name": "R", "last_name": "B3", "position": "RB", "team": "AAA",
        "age": 22, "years_exp": 0, "active": True,
    }}
    custom_rosters = [
        {"roster_id": 1, "owner_id": "U1",
         "players": ["p_qb", "p_rb", "p_wr", "p_rb3"],
         "starters": ["p_qb", "p_rb", "p_wr", "0"],
         "settings": {"wins": 6, "losses": 3, "fpts": 1284, "fpts_decimal": 0,
                      "fpts_against": 1244, "fpts_against_decimal": 0}},
    ]
    extended_proj = _WEEKLY_PROJ + [
        {"player_id": "p_rb3", "stats": {"rush_yd": 200.0, "rush_td": 2.0}},
    ]
    _seed(monkeypatch, tmp_path, _tracked(), extra={
        f"{V1}/league/L1/rosters": custom_rosters,
        f"{V1}/players/nfl": extended_players,
        f"{PROJECTIONS}/2026/10": extended_proj,
    })
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    body = res.json()
    changes = [d for d in body["diff"] if d["status"] != "match"]
    assert [(d["slot_label"], d["status"], d["current"], d["optimal"]["player_id"])
            for d in changes] == [("FLEX", "suggested_swap", None, "p_rb3")]

def test_lineup_never_recommends_another_teams_player(monkeypatch, tmp_path):
    """`weekly_value`'s VOR/replacement-level math legitimately needs the
    WHOLE league's rostered players as its pool (same as power_ranking.py
    does for the season view) -- but the lineup SOLVE must only ever pick
    from the tracked user's own roster. A bug here would let
    `optimal_slots` recommend starting a player on a DIFFERENT roster,
    which is not merely wrong but literally impossible to act on.

    None of this file's other tests isolate this: the base fixture's
    roster 2 (`p_rb2`) always scores worse than roster 1's own players in
    every other test's numbers, and the swap/missed-row tests drop roster
    2 from the payload entirely, so a cross-team leak would never surface
    in either. This test gives roster 2 an extra player (`p_other_wr`)
    that heavily outscores everything on roster 1 -- if `optimal_slots`
    were ever run against the full-league pool instead of roster 1's own,
    `p_other_wr` would win roster 1's FLEX slot outright.
    """
    extended_players = {**_PLAYERS, "p_other_wr": {
        "first_name": "O", "last_name": "WR", "position": "WR", "team": "AAA",
        "age": 24, "years_exp": 2, "active": True,
    }}
    custom_rosters = [
        _ROSTERS[0],  # roster 1 (the tracked user) -- unchanged
        {"roster_id": 2, "owner_id": "U2",
         "players": ["p_rb2", "p_other_wr"], "starters": ["p_rb2", "p_other_wr"],
         "settings": {"wins": 3, "losses": 6, "fpts": 1100, "fpts_against": 1250}},
    ]
    extended_proj = _WEEKLY_PROJ + [
        # Far higher than anything on roster 1: rec20*1 + rec_yd300*0.1
        # + rec_td5*6 = 20 + 30 + 30 = 80 points, vs. roster 1's best
        # (p_wr at 22.5).
        {"player_id": "p_other_wr", "stats": {"rec": 20.0, "rec_yd": 300.0, "rec_td": 5.0}},
    ]
    _seed(monkeypatch, tmp_path, _tracked(), extra={
        f"{V1}/league/L1/rosters": custom_rosters,
        f"{V1}/players/nfl": extended_players,
        f"{PROJECTIONS}/2026/10": extended_proj,
    })
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    assert res.status_code == 200
    body = res.json()

    all_ids = set()
    for row in body["diff"]:
        if row["current"] is not None:
            all_ids.add(row["current"]["player_id"])
        if row["optimal"] is not None:
            all_ids.add(row["optimal"]["player_id"])
    assert "p_other_wr" not in all_ids
    assert "p_rb2" not in all_ids


def test_lineup_week_locked_true_once_every_game_has_started(monkeypatch, tmp_path):
    all_locked = [{**g, "status": "complete"} for g in _SCHEDULE_2026]
    _seed(monkeypatch, tmp_path, _tracked(), extra={f"{SCHEDULE}/2026": all_locked})
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    assert res.json()["week_locked"] is True


def test_lineup_returns_400_for_a_non_sleeper_provider(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked(provider="espn", league_key="espn:E1:2026"))
    monkeypatch.setattr(app_mod, "_STORE", store)
    res = TestClient(create_app()).get("/api/leagues/espn:E1:2026/lineup")
    assert res.status_code == 400


def test_lineup_returns_404_for_an_unknown_league(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    monkeypatch.setattr(app_mod, "_STORE", store)
    res = TestClient(create_app()).get("/api/leagues/sleeper:UNKNOWN:2026/lineup")
    assert res.status_code == 404


def test_lineup_degrades_gracefully_when_schedule_fetch_fails(monkeypatch, tmp_path):
    """The schedule endpoint is unofficial -- a failure must not 502 the
    whole response, per the plan's Global Constraints. Everything just
    reads as unlocked."""
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked())
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(tmp_path / "ffdo.db"))

    base_resp = {
        f"{V1}/state/nfl": _STATE, f"{V1}/league/L1/rosters": _ROSTERS,
        f"{V1}/league/L1/users": _USERS, f"{V1}/players/nfl": _PLAYERS,
        f"{PROJECTIONS}/2026/10": _WEEKLY_PROJ,
    }

    class _FlakySchedule:
        def __init__(self, *a, **k): pass
        def get_json(self, url, *a, **k):
            if "/schedule/" in url:
                raise RuntimeError("GET ... failed after 4 attempts")
            for key, val in base_resp.items():
                if key in url:
                    return val
            return []
        def close(self): pass

    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _FlakySchedule)
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    assert res.status_code == 200
    body = res.json()
    assert body["week_locked"] is False

    # Regression guard for the "empty schedule collapses every team to a
    # bye" bug: a failed/empty schedule fetch must leave `bye_teams` empty
    # (no info available), NOT "every team in the league" -- the latter
    # excludes every player from `valued` entirely, which zeroes out
    # `value` for every player in the diff. Hand-verified VOR math (same
    # fixture as `test_lineup_payload_is_well_formed`, unaffected by
    # schedule data either way): weekly points are p_qb=18.4, p_rb=20.0,
    # p_wr=22.5, p_rb2=9.5 (`score_stats` against `_WEEKLY_PROJ` and the
    # league's scoring settings). The RB pool is [p_rb, p_rb2]; with
    # `num_teams=2` the dedicated RB slot's 2 greedy passes fully consume
    # that 2-deep pool, pinning the replacement floor at p_rb2's own value
    # (9.5) -- so p_rb's real VOR is 20.0 - 9.5 = 10.5, genuine positive
    # headroom, not the collapsed-to-0.0 value the bug produced for every
    # player (when every player is wrongly excluded as "on bye", `valued`
    # is empty and every player's displayed value falls back to 0.0).
    diff_rows = body["diff"]
    assert len(diff_rows) == 4
    rb_row = next(d for d in diff_rows if d["slot_label"] == "RB")
    assert rb_row["current"] is not None
    assert rb_row["current"]["player_id"] == "p_rb"
    assert rb_row["current"]["value"] == 10.5
    # The bug also degenerated every row to `optimal: null` -- confirm the
    # diff isn't universally the garbage-collapsed shape.
    assert any(d["current"] is not None for d in diff_rows)


def test_lineup_ledger_is_written_on_first_view_and_not_overwritten_on_second(
        monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked())
    client = TestClient(create_app())
    first = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
    second = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
    assert first["ledger"]["recorded_at"] == second["ledger"]["recorded_at"]


def test_lineup_ledger_resolves_once_the_week_is_fully_locked(monkeypatch, tmp_path):
    # The schedule fetch sits behind a 60s `_TTLCache` (see app.py) so
    # `/lineup` doesn't hit Sleeper's unofficial full-season schedule feed
    # on every request. That cache instance is constructed lazily, inside
    # `create_app()`'s closure, on the FIRST call below -- and `_TTLCache`
    # binds `self._now = time.monotonic` by value at construction time, not
    # by dynamic lookup. So the fake clock must be installed BEFORE that
    # first call (same idiom as
    # test_app.py::test_ttlcache_serves_cached_value_within_ttl_without_refetching
    # / test_ttlcache_refetches_after_ttl_elapses), then advanced past the
    # TTL before the second call to force a real refetch of the
    # now-fully-locked schedule.
    fake_now = [0.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])

    all_locked = [{**g, "status": "complete"} for g in _SCHEDULE_2026]
    _seed(monkeypatch, tmp_path, _tracked())
    client = TestClient(create_app())
    client.get("/api/leagues/sleeper:L1:2026/lineup")   # first view -- records the row

    fake_now[0] = 61.0   # past the 60s TTL -- forces a real refetch
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient",
                        _recording_client({f"{SCHEDULE}/2026": all_locked}))
    resolved = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
    # Derivation: roster 1's starters are ["p_qb", "p_rb", "p_wr", "0"] --
    # i.e. current_starters == ("p_qb", "p_rb", "p_wr", None). With
    # _WEEKLY_PROJ's numbers, VOR per slot works out to p_qb=0.0 (its own
    # replacement floor, only QB in the pool), p_rb=10.5 (RB pool of
    # [p_rb, p_rb2] gives p_rb real headroom over the floor p_rb2=0.0),
    # p_wr=0.0 (only WR in the pool), and FLEX has no remaining eligible
    # player once RB/WR pools are each exhausted by the dedicated slots
    # (num_teams=2 consumes the whole 2-deep RB pool, the 1-deep WR pool).
    # So `optimal_slots` returns exactly {0: "p_qb", 1: "p_rb", 2: "p_wr",
    # 3: None} -- IDENTICAL to `current_starters` slot for slot. The first
    # `.get()` call's `record_if_absent` therefore stores a recommendation
    # that already matches the original `actual` in every slot, so (after
    # the ledger's actionable-only-grading fix) there is nothing actionable
    # at all, and `resolve()` short-circuits straight to "full" -- the
    # second call's unchanged roster data as `final_actual` can't change
    # that outcome, since no slot was ever actionable to begin with.
    assert resolved["ledger"]["followed"] == "full"


_ALL_PRE_GAME = [{**g, "status": "pre_game"} for g in _SCHEDULE_2026]


def test_lineup_ledger_scores_a_followed_reshuffle_as_fully_followed(monkeypatch, tmp_path):
    """The best lineup lists p_wr at WR and p_wr2 at FLEX, but the screen only
    says "p_wr2 in for p_wr3 at WR". Doing exactly that is following it."""
    fake_now = [0.0]   # installed before the first request -- see the test above
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])
    wr = _PLAYERS["p_wr"]
    players = {**_PLAYERS, "p_wr2": wr, "p_wr3": wr}
    proj = _WEEKLY_PROJ + [{"player_id": "p_wr2", "stats": {"rec_yd": 150.0}},
                           {"player_id": "p_wr3", "stats": {"rec_yd": 50.0}}]

    def _feeds(starters, status):
        return {
            f"{V1}/league/L1/rosters": [{
                **_ROSTERS[0], "starters": starters,
                "players": ["p_qb", "p_rb", "p_wr", "p_wr2", "p_wr3"]}],
            f"{V1}/players/nfl": players,
            f"{PROJECTIONS}/2026/10": proj,
            f"{SCHEDULE}/2026": [{**g, "status": status} for g in _SCHEDULE_2026],
        }

    _seed(monkeypatch, tmp_path, _tracked(),
          extra=_feeds(["p_qb", "p_rb", "p_wr3", "p_wr"], "pre_game"))
    client = TestClient(create_app())
    first = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
    assert [(d["slot_label"], d["current"]["player_id"], d["optimal"]["player_id"])
            for d in first["diff"] if d["status"] == "suggested_swap"] == [
        ("WR", "p_wr3", "p_wr2")]
    wr_row = first["diff"][2]
    assert (wr_row["moves"], wr_row["benched"]["player_id"]) == ([], "p_wr3")

    fake_now[0] = 61.0   # past the schedule cache's TTL
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _recording_client(
        _feeds(["p_qb", "p_rb", "p_wr2", "p_wr"], "complete")))
    resolved = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
    assert resolved["ledger"]["followed"] == "full"


def test_lineup_espn_ledger_saves_the_swaps_shown(monkeypatch, tmp_path):
    """p_wr only fits FLEX, so p_rb moves from there to RB and p_rb2 sits.
    The lineup and home screens both get the whole change, and the ledger
    saves it."""
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked(
        league_key="espn:E1:2026", provider="espn", provider_league_id="E1", roster_id=1,
        roster_positions=("QB", "RB", "FLEX", "BN")))
    store.put_credential(ProviderCredential("espn", "{SWID}", "s2value", "{SWID}", "t"))
    ledger = LineupLedger(tmp_path / "ffdo.db")
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", ledger)
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient",
                        _recording_client({f"{SCHEDULE}/2026": _ALL_PRE_GAME}))
    entries = [{"playerId": pid, "lineupSlotId": slot, "playerPoolEntry": {"player": {"stats": []}}}
               for pid, slot in ((9001, 0), (9004, 2), (9002, 23), (9003, 20))]
    team = {**_ESPN_LINEUP_LEAGUE_RAW["teams"][0], "roster": {"entries": entries}}
    FakeEspn, _calls = _recording_espn_client({
        "seasons/2026/players": _ESPN_LINEUP_PLAYER_POOL_RAW,
        "leagues/E1": {**_ESPN_LINEUP_LEAGUE_RAW, "teams": [team]},
    })
    monkeypatch.setattr("ffdo.ingest.espn.client.EspnClient", FakeEspn)

    body = TestClient(create_app()).get("/api/leagues/espn:E1:2026/lineup").json()

    assert [(d["slot_label"], d["current"]["player_id"], d["optimal"]["player_id"])
            for d in body["diff"] if d["status"] == "suggested_swap"] == [
        ("FLEX", "p_rb", "p_wr")]
    flex = body["diff"][2]
    assert flex["moves"] == [{"player_id": "p_rb", "name": "R B", "to_slot": "RB"}]
    assert flex["benched"]["player_id"] == "p_rb2"
    assert ledger.get("espn:E1:2026", 2026, 10).recommended == {0: "p_qb", 1: "p_rb", 2: "p_wr"}

    card = TestClient(create_app()).get("/api/leagues/espn:E1:2026/home-summary").json()
    flex = card["starters"][2]
    assert (flex["swap_to"], flex["benched"]) == ("W R", "R B2")
    assert [(m["name"], m["to_slot"]) for m in flex["moves"]] == [("R B", "RB")]


def _espn_entry(name, position_id, stats):
    return {"player": {
        "id": name, "fullName": name, "defaultPositionId": position_id, "proTeamId": 1,
        "stats": [{"statSourceId": 1, "statSplitTypeId": 1, "seasonId": 2026,
                   "scoringPeriodId": 10, "stats": stats}]}}


def _espn_weekly(monkeypatch, players):
    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch",
                        lambda season: players)


_OUTAGE = RuntimeError("GET ... failed after 4 attempts")


def _without_sleeper_weekly_projections(monkeypatch, answer=_OUTAGE):
    """Sleeper's weekly projections give `answer`, or raise it if it is an
    error. Everything else on Sleeper still answers."""
    base = _recording_client()

    class _C(base):
        def get_json(self, url, *a, **k):
            if f"{PROJECTIONS}/2026/10" in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return super().get_json(url, *a, **k)

    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _C)


def test_lineup_averages_espns_projections_with_sleepers(monkeypatch, tmp_path):
    # Sleeper alone has the starter p_wr (22.5) well ahead of p_wr2. ESPN
    # has it the other way round by more, so the average does too.
    extended_players = {**_PLAYERS, "p_wr2": {
        "first_name": "W", "last_name": "R2", "position": "WR", "team": "AAA",
        "age": 23, "years_exp": 1, "active": True,
    }}
    custom_rosters = [
        {"roster_id": 1, "owner_id": "U1",
         "players": ["p_qb", "p_rb", "p_wr", "p_wr2"],
         "starters": ["p_qb", "p_rb", "p_wr"],
         "settings": {"wins": 6, "losses": 3, "fpts": 1284, "fpts_against": 1244}},
    ]
    extended_proj = _WEEKLY_PROJ + [
        {"player_id": "p_wr2", "stats": {"rec": 5.0, "rec_yd": 60.0}},
    ]
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra={
        f"{V1}/league/L1/rosters": custom_rosters,
        f"{V1}/players/nfl": extended_players,
        f"{PROJECTIONS}/2026/10": extended_proj,
    })

    def _wr_row():
        body = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup").json()
        return next(d for d in body["diff"] if d["slot_label"] == "WR")

    assert _wr_row()["status"] == "match"

    _espn_weekly(monkeypatch, [
        _espn_entry("W R", 3, {"53": 1.0, "42": 5.0}),
        _espn_entry("W R2", 3, {"53": 10.0, "42": 150.0, "43": 2.0}),
    ])
    row = _wr_row()
    assert row["status"] == "suggested_swap"
    assert row["current"]["player_id"] == "p_wr"
    assert row["optimal"]["player_id"] == "p_wr2"


def test_lineup_uses_sleeper_alone_and_asks_espn_once_while_it_is_down(monkeypatch, tmp_path):
    calls = []

    def _down(season):
        calls.append(season)
        raise httpx.ConnectError("ESPN is down")

    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch", _down)
    _seed(monkeypatch, tmp_path, _tracked())
    client = TestClient(create_app())

    first = client.get("/api/leagues/sleeper:L1:2026/lineup")
    second = client.get("/api/leagues/sleeper:L1:2026/lineup")

    assert first.status_code == second.status_code == 200
    # Sleeper's numbers alone: p_rb's 20.0 points over p_rb2's 9.5.
    rb_row = next(d for d in first.json()["diff"] if d["slot_label"] == "RB")
    assert rb_row["current"]["value"] == 10.5
    assert first.json()["diff"] == second.json()["diff"]
    assert calls == [2026]


@pytest.mark.parametrize("answer", [
    _OUTAGE, None, {"error": "oops"}, [None],
    json.JSONDecodeError("Expecting value", "<html>", 0),
], ids=["outage", "null", "object", "null row", "non-JSON"])
def test_lineup_uses_espn_alone_while_sleepers_weekly_feed_is_down(
        monkeypatch, tmp_path, caplog, answer):
    _seed(monkeypatch, tmp_path, _tracked())
    _without_sleeper_weekly_projections(monkeypatch, answer)
    _espn_weekly(monkeypatch, [
        _espn_entry("R B", 2, {"24": 90.0}),
        _espn_entry("R B2", 2, {"24": 40.0}),
    ])

    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")

    assert res.status_code == 200
    rb_row = next(d for d in res.json()["diff"] if d["slot_label"] == "RB")
    assert rb_row["current"]["value"] == 5.0
    assert "Sleeper failed for week 10" in caplog.text


@pytest.mark.parametrize("espn_players", [None, []])
def test_lineup_502s_when_neither_source_has_projections(monkeypatch, tmp_path, espn_players):
    _seed(monkeypatch, tmp_path, _tracked())
    _without_sleeper_weekly_projections(monkeypatch)
    if espn_players is not None:   # answers, but with nothing to use
        _espn_weekly(monkeypatch, espn_players)

    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")

    assert res.status_code == 502


def test_lineup_asks_espn_once_while_both_sources_are_down(monkeypatch, tmp_path):
    calls = []

    def _down(season):
        calls.append(season)
        raise httpx.ConnectError("ESPN is down")

    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch", _down)
    _seed(monkeypatch, tmp_path, _tracked())
    _without_sleeper_weekly_projections(monkeypatch)
    client = TestClient(create_app())

    statuses = [client.get("/api/leagues/sleeper:L1:2026/lineup").status_code
                for _ in range(2)]

    assert statuses == [502, 502]
    assert calls == [2026]


def test_lineup_warns_when_espn_answers_with_nothing_usable(monkeypatch, tmp_path, caplog):
    """A changed feed format would otherwise go unnoticed."""
    _seed(monkeypatch, tmp_path, _tracked())
    _espn_weekly(monkeypatch, [{"player": {"id": 1, "renamed": True}}])

    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")

    assert res.status_code == 200
    assert "ESPN had no usable projections for 2026" in caplog.text


# -- late scratches --

_P_WR2 = {"first_name": "W", "last_name": "R2", "position": "WR", "team": "AAA",
          "age": 23, "years_exp": 1, "active": True}
_WR2_PROJ = {"player_id": "p_wr2", "stats": {"rec": 5.0, "rec_yd": 60.0}}
_ROSTERS_WITH_WR2 = [{**_ROSTERS[0], "players": ["p_qb", "p_rb", "p_wr", "p_wr2"]}]
# p_wr is healthy in the day-old player list but ruled out in the weekly feed,
# which has dropped his projection.
_WR_RULED_OUT = [row for row in _WEEKLY_PROJ if row["player_id"] != "p_wr"] + [
    _WR2_PROJ, {"player_id": "p_wr", "stats": {}, "player": {"injury_status": "Out"}}]


def _scratch_extra(**over):
    return {f"{V1}/league/L1/rosters": _ROSTERS_WITH_WR2,
            f"{V1}/players/nfl": {**_PLAYERS, "p_wr2": _P_WR2},
            f"{PROJECTIONS}/2026/10": _WR_RULED_OUT, **over}


def _lineup_scratches():
    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")
    assert res.status_code == 200
    return res.json()["scratches"]


def test_lineup_warns_about_a_scratched_starter_and_names_his_replacement(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra=_scratch_extra())
    assert _lineup_scratches() == [{
        "player_id": "p_wr", "name": "W R", "team": "CCC", "slot_label": "WR",
        "status": "Out", "moves": [],
        "replacement": {"player_id": "p_wr2", "name": "W R2", "team": "AAA", "points": 11.0},
    }]


def test_lineup_has_no_scratches_when_every_starter_can_play(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked())
    assert _lineup_scratches() == []


def test_lineup_clears_a_scratch_the_player_list_still_has(monkeypatch, tmp_path):
    """The other way round: the day-old list says "Out", the feed says he plays."""
    players = {**_PLAYERS, "p_wr2": _P_WR2,
               "p_wr": {**_PLAYERS["p_wr"], "injury_status": "Out"}}
    feed = _WEEKLY_PROJ + [_WR2_PROJ, {
        "player_id": "p_wr", "stats": {"rec": 7.0, "rec_yd": 95.0},
        "player": {"injury_status": None}}]
    _seed(monkeypatch, tmp_path, _tracked(), extra=_scratch_extra(**{
        f"{V1}/players/nfl": players, f"{PROJECTIONS}/2026/10": feed}))
    assert _lineup_scratches() == []


def test_lineup_uses_the_player_lists_status_when_the_fresh_one_fails(monkeypatch, tmp_path):
    players = {**_PLAYERS, "p_wr2": _P_WR2,
               "p_wr": {**_PLAYERS["p_wr"], "injury_status": "Out"}}
    _seed(monkeypatch, tmp_path, _tracked(),
          extra=_scratch_extra(**{f"{V1}/players/nfl": players}))

    def _down(*args):
        raise httpx.ConnectError("down")
    monkeypatch.setattr("ffdo.ingest.sleeper.weekly_projections.fetch_news", _down)
    assert [s["player_id"] for s in _lineup_scratches()] == ["p_wr"]


def test_lineup_has_no_scratches_outside_the_regular_season(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked(), extra=_scratch_extra(**{
        f"{V1}/state/nfl": {**_STATE, "season_type": "post"}}))
    assert _lineup_scratches() == []


def test_lineup_espn_warns_about_a_scratched_starter(monkeypatch, tmp_path):
    store = LeagueStore(tmp_path / "ffdo.db")
    store.upsert(_tracked(
        league_key="espn:E1:2026", provider="espn", provider_league_id="E1", roster_id=1))
    store.put_credential(ProviderCredential("espn", "{SWID}", "s2value", "{SWID}", "t"))
    monkeypatch.setattr(app_mod, "_STORE", store)
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(tmp_path / "ffdo.db"))
    monkeypatch.setattr("ffdo.ingest.client.SleeperClient", _recording_client(_scratch_extra()))
    FakeEspn, _calls = _recording_espn_client({
        "seasons/2026/players": _ESPN_LINEUP_PLAYER_POOL_RAW,
        "leagues/E1": _ESPN_LINEUP_LEAGUE_RAW,
    })
    monkeypatch.setattr("ffdo.ingest.espn.client.EspnClient", FakeEspn)
    body = TestClient(create_app()).get("/api/leagues/espn:E1:2026/lineup").json()
    assert [(s["player_id"], s["replacement"]) for s in body["scratches"]] == [("p_wr", None)]


# p_star, the starting back, is ruled out. The feed hasn't raised his backup
# yet, who still projects below p_other.
_STAR_OUT_PLAYERS = {**_PLAYERS, **{
    pid: {"first_name": "The", "last_name": name, "position": "RB", "team": team,
          "age": 25, "years_exp": 3, "active": True}
    for pid, name, team in (("p_star", "Star", "AAA"), ("p_backup", "Backup", "AAA"),
                            ("p_other", "Other", "CCC"))}}


def _rush(pid, yards, status=None):
    return {"player_id": pid, "stats": {"rush_yd": yards} if yards else {},
            "player": {"injury_status": status}}


def _star_out(*, team_started=False, star_yards=0):
    return {
        f"{V1}/players/nfl": _STAR_OUT_PLAYERS,
        f"{V1}/league/L1/rosters": [
            {"roster_id": 1, "owner_id": "U1",
             "players": ["p_qb", "p_star", "p_backup", "p_other", "p_wr"],
             "starters": ["p_qb", "p_star", "p_wr"],
             "settings": {"wins": 6, "losses": 3, "fpts": 1284, "fpts_decimal": 0,
                          "fpts_against": 1244, "fpts_against_decimal": 0}}],
        f"{PROJECTIONS}/2026/10": _WEEKLY_PROJ + [
            _rush("p_star", star_yards, "Out"), _rush("p_backup", 60), _rush("p_other", 80)],
        f"{PROJECTIONS}/2026/9": [
            _rush("p_star", 150), _rush("p_backup", 55), _rush("p_other", 80)],
        f"{SCHEDULE}/2026": [
            {**_SCHEDULE_2026[0], "status": "in_game" if team_started else "pre_game"},
            _SCHEDULE_2026[1]],
    }


def _star_out_page(monkeypatch, tmp_path, page, **over):
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra=_star_out(**over))
    res = TestClient(create_app()).get(f"/api/leagues/sleeper:L1:2026/{page}")
    assert res.status_code == 200
    return res.json()


def test_lineup_and_its_alert_start_the_backup_before_the_feed_raises_him(monkeypatch, tmp_path):
    body = _star_out_page(monkeypatch, tmp_path, "lineup")
    row = next(d for d in body["diff"] if d["slot_label"] == "RB")
    assert (row["status"], row["optimal"]["name"], row["optimal"]["raised_by"]) == (
        "suggested_swap", "The Backup", "The Star")
    [scratch] = body["scratches"]
    # 5.5 last week, and a third of the star's 15.
    assert (scratch["replacement"]["name"], scratch["replacement"]["points"]) == (
        "The Backup", pytest.approx(5.5 + 0.33 * 15, abs=0.06))


def test_the_home_screen_names_the_same_replacement(monkeypatch, tmp_path):
    lineup = _star_out_page(monkeypatch, tmp_path, "lineup")
    home = _star_out_page(monkeypatch, tmp_path, "home-summary")
    assert home["scratches"] == lineup["scratches"]
    assert next(r for r in home["starters"] if r["slot_label"] == "RB")["swap_to"] == "The Backup"


def test_a_starter_hurt_in_the_game_does_not_raise_his_backup(monkeypatch, tmp_path):
    """He is ruled out for next week. The backup didn't have his job today."""
    body = _star_out_page(monkeypatch, tmp_path, "lineup", team_started=True, star_yards=150)
    assert not any(player and player["raised_by"] for d in body["diff"]
                   for player in (d["current"], d["optimal"], d["benched"]))


# -- a starter whose projection disappears --

class _SundayNoon(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 15, 17, 0, tzinfo=tz)


def _unprojected_extra(*, status="pre_game", date="2026-11-15", teammates=10, team_plays=True):
    """p_wr has only a draft position left, while his team CCC is projected.
    ESPN isn't asked; nothing but the gap says he may not play."""
    mates = [{"player_id": f"ccc{i}", "stats": {"rec_yd": 10.0}, "player": {"team": "CCC"}}
             for i in range(teammates)]
    feed = [row for row in _WEEKLY_PROJ if row["player_id"] != "p_wr"] + [
        _WR2_PROJ, *mates,
        {"player_id": "p_wr", "stats": {"adp_dd_ppr": 1000.0},
         "player": {"team": "CCC", "injury_status": None}}]
    games = [{"status": status, "date": date, "home": "CCC" if team_plays else "EEE",
              "away": "FFF", "week": 10},
             {"status": "pre_game", "date": "2026-11-16", "home": "AAA", "away": "BBB",
              "week": 10}]
    return _scratch_extra(**{f"{PROJECTIONS}/2026/10": feed, f"{SCHEDULE}/2026": games})


def _unprojected_scratches(monkeypatch, tmp_path, **over):
    monkeypatch.setattr(app_mod, "datetime", _SundayNoon)
    _seed(monkeypatch, tmp_path, _tracked(
        roster_positions=("QB", "RB", "WR", "BN", "BN")), extra=_unprojected_extra(**over))
    return [(s["player_id"], s["status"], (s["replacement"] or {}).get("player_id"))
            for s in _lineup_scratches()]


def test_lineup_warns_when_a_starters_projection_disappears(monkeypatch, tmp_path):
    assert _unprojected_scratches(monkeypatch, tmp_path) == [("p_wr", "Unprojected", "p_wr2")]


def test_lineup_warns_even_while_espn_still_projects_him(monkeypatch, tmp_path):
    _espn_weekly(monkeypatch, [_espn_entry("W R", 3, {"42": 90.0, "53": 6.0})])
    assert _unprojected_scratches(monkeypatch, tmp_path) == [("p_wr", "Unprojected", "p_wr2")]


@pytest.mark.parametrize("over", [
    {"team_plays": False},        # on a bye
    {"status": "in_game"},        # his game has started
    {"date": "2026-11-16"},       # he plays tomorrow
    {"teammates": 3},             # the feed is missing most of his team
], ids=["bye", "started", "tomorrow", "patchy feed"])
def test_lineup_does_not_warn_about_a_missing_projection_that_means_nothing(
        monkeypatch, tmp_path, over):
    assert _unprojected_scratches(monkeypatch, tmp_path, **over) == []


def test_lineup_does_not_warn_about_projections_it_could_not_fetch(monkeypatch, tmp_path):
    def _down(*args):
        raise httpx.ReadTimeout("too slow")
    monkeypatch.setattr("ffdo.ingest.sleeper.weekly_projections.fetch_news", _down)
    assert _unprojected_scratches(monkeypatch, tmp_path) == []


def test_an_outage_after_a_good_answer_drops_the_gap_but_keeps_the_injuries(
        monkeypatch, tmp_path):
    monkeypatch.setattr(app_mod, "datetime", _SundayNoon)
    extra = _unprojected_extra()
    extra[f"{PROJECTIONS}/2026/10"].append(
        {"player_id": "p_qb", "stats": {}, "player": {"team": "AAA", "injury_status": "Out"}})
    _seed(monkeypatch, tmp_path, _tracked(), extra=extra)
    clock = [1000.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: clock[0])
    client = TestClient(create_app())

    def scratched():
        body = client.get("/api/leagues/sleeper:L1:2026/lineup").json()
        return [s["player_id"] for s in body["scratches"]]

    assert scratched() == ["p_qb", "p_wr"]

    def _down(*args):
        raise httpx.ReadTimeout("too slow")
    monkeypatch.setattr("ffdo.ingest.sleeper.weekly_projections.fetch_news", _down)
    clock[0] += 301
    assert scratched() == ["p_qb"]


def test_lineup_warns_when_espn_has_other_weeks_but_not_this_one(monkeypatch, tmp_path, caplog):
    _seed(monkeypatch, tmp_path, _tracked())
    entry = _espn_entry("R B", 2, {"24": 90.0})
    entry["player"]["stats"][0]["scoringPeriodId"] = 9
    _espn_weekly(monkeypatch, [entry])

    res = TestClient(create_app()).get("/api/leagues/sleeper:L1:2026/lineup")

    assert res.status_code == 200
    assert "ESPN had no usable projections for week 10" in caplog.text
