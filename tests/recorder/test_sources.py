from __future__ import annotations

import json
import ssl
from datetime import datetime, timezone

import httpx
import pytest

from ffdo.recorder import sources

# Bound at import, before the autouse fixture replaces the module attribute.
_REAL_FETCH_JSON = sources.fetch_json


@pytest.fixture
def serve(monkeypatch):
    """Answer fetches with canned bodies, recording each URL and its headers."""
    calls: list[tuple[str, dict[str, str]]] = []

    def install(*bodies):
        queue = list(bodies)

        def fake(url, headers=None):
            calls.append((url, dict(headers or {})))
            return queue.pop(0) if len(queue) > 1 else queue[0]

        monkeypatch.setattr(sources, "fetch_json", fake)
        return calls

    return install


def _sleeper_row(player_id, stats, injury=None):
    return {
        "player_id": player_id, "team": "SF", "opponent": "LAC",
        "last_modified": 1797915608324,
        "player": {"first_name": "Test", "last_name": f"Player{player_id}",
                   "position": "QB", "injury_status": injury},
        "stats": stats,
    }


_UNPUBLISHED = {"gp": 1.0, "adp_ppr": 999.0, "adp_std": 999.0}


def _espn_stat(points, *, week, season=2026, source=1, split=1):
    return {"appliedTotal": points, "seasonId": season, "scoringPeriodId": week,
            "statSourceId": source, "statSplitTypeId": split, "stats": {"24": points * 3}}


def _espn_entry(player_id, *, stats=None, ownership=None, ranks=None):
    return {"id": player_id, "player": {
        "fullName": f"Test Player{player_id}", "defaultPositionId": 2, "proTeamId": 25,
        "injuryStatus": "ACTIVE", "ownership": ownership,
        "draftRanksByRankType": ranks, "stats": stats,
    }}


# -- fetching ---------------------------------------------------------------

def test_fetch_json_sends_the_headers_and_no_cookie(monkeypatch):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    real_client = httpx.Client
    monkeypatch.setattr(sources.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handle), **kwargs))

    assert _REAL_FETCH_JSON("https://example.test/a", {"X-Test": "1"}) == {"ok": True}
    assert seen[0].headers["X-Test"] == "1"
    assert "cookie" not in seen[0].headers


def test_fetches_share_one_ssl_context(monkeypatch):
    """Making one takes far longer than a request, and bids are polled every second."""
    used = []
    real_client = httpx.Client

    def client(**kwargs):
        used.append(kwargs["verify"])
        return real_client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={})), **kwargs)

    monkeypatch.setattr(sources.httpx, "Client", client)
    _REAL_FETCH_JSON("https://example.test/a")
    _REAL_FETCH_JSON("https://example.test/b")

    assert used[0] is used[1]
    assert used[0].verify_mode == ssl.CERT_REQUIRED and used[0].check_hostname


def test_nfl_state_converts_the_season_and_keeps_week_zero(serve):
    calls = serve({"week": 0, "season": "2026", "season_type": "pre",
                   "season_start_date": "2026-09-09", "display_week": 1})

    assert sources.nfl_state() == {"season": 2026, "week": 0, "season_type": "pre",
                                   "season_start_date": "2026-09-09"}
    assert calls[0][0] == "https://api.sleeper.app/v1/state/nfl"


# -- Sleeper projections ----------------------------------------------------

def test_sleeper_season_keeps_stats_and_real_adp(serve):
    calls = serve([
        _sleeper_row("1", {"gp": 17.0, "pass_yd": 250.1, "adp_ppr": 12.3, "adp_std": 999.0}),
        _sleeper_row("2", _UNPUBLISHED),
        _sleeper_row("3", {"gp": 1.0, "adp_ppr": 150.0}),
    ])

    players = sources.sleeper_season(2026)["players"]

    assert [p["id"] for p in players] == ["1", "3"]
    assert players[0] == {
        "id": "1", "name": "Test Player1", "pos": "QB", "team": "SF", "opp": "LAC",
        "injury": None, "updated": 1797915608324,
        "stats": {"gp": 17.0, "pass_yd": 250.1, "adp_ppr": 12.3},
    }
    assert calls[0][0] == (
        "https://api.sleeper.app/projections/nfl/2026?season_type=regular"
        "&position[]=QB&position[]=RB&position[]=WR&position[]=TE"
        "&position[]=DEF&position[]=K")


def test_unpublished_sleeper_season_is_an_empty_source(serve):
    serve([_sleeper_row("1", _UNPUBLISHED), _sleeper_row("2", _UNPUBLISHED)])

    with pytest.raises(sources.EmptySourceError):
        sources.sleeper_season(2027)


def test_sleeper_adp_alone_is_not_a_published_season(serve):
    serve([_sleeper_row("1", {"gp": 1.0, "adp_ppr": 12.3})])

    with pytest.raises(sources.EmptySourceError):
        sources.sleeper_season(2027)


def test_sleeper_week_keeps_injury_status(serve):
    calls = serve([
        _sleeper_row("1", {"pass_yd": 250.1}, injury="Questionable"),
        _sleeper_row("2", {"gp": 1.0, "adp_ppr": 12.3}),
    ])

    players = sources.sleeper_week(2026, 16)["players"]

    assert [(p["id"], p["injury"]) for p in players] == [("1", "Questionable")]
    assert calls[0][0].startswith(
        "https://api.sleeper.app/projections/nfl/2026/16?season_type=regular&")


def test_positional_adp_is_not_a_projection(serve):
    serve([
        _sleeper_row("1", {"pass_yd": 250.1}),
        _sleeper_row("2", {"gp": 1.0, "pos_adp_dd_ppr": 12.0}),
    ])

    assert [p["id"] for p in sources.sleeper_week(2026, 16)["players"]] == ["1"]


def test_placeholder_adp_is_dropped(serve):
    serve([_sleeper_row("1", {"pass_yd": 1000.0, "adp_dd_ppr": 1000.0, "adp_ppr": 999.0,
                              "pos_adp_dd_ppr": 1000.0, "adp_std": 998.5})])

    [player] = sources.sleeper_week(2026, 16)["players"]

    assert player["stats"] == {"pass_yd": 1000.0, "adp_std": 998.5}


# -- ESPN projections -------------------------------------------------------

def test_espn_week_picks_the_matching_projection(serve):
    calls = serve({"players": [
        _espn_entry(1, stats=[
            _espn_stat(8.0, week=15),
            _espn_stat(30.0, week=16, source=0),
            _espn_stat(40.0, week=16, season=2025),
            _espn_stat(250.0, week=0, split=0),
            _espn_stat(19.2, week=16),
        ]),
        _espn_entry(2, stats=[_espn_stat(8.0, week=15)],
                    ownership={"averageDraftPosition": 4.0}),
    ]})

    players = sources.espn_week(2026, 16)["players"]

    assert [p["id"] for p in players] == [1]
    assert players[0]["name"] == "Test Player1"
    assert (players[0]["pos"], players[0]["pro_team"], players[0]["injury"]) == (2, 25, "ACTIVE")
    assert players[0]["points"] == 19.2
    assert players[0]["stats"] == {"24": pytest.approx(57.6)}
    url, headers = calls[0]
    assert url == (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026"
        "/segments/0/leaguedefaults/3?view=kona_player_info&scoringPeriodId=16")
    assert json.loads(headers["X-Fantasy-Filter"]) == {"players": {
        "filterSlotIds": {"value": [0, 2, 4, 6, 16, 17]},
        "limit": 2000,
        "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        "filterStatsForExternalIds": {"value": [202616]},
    }}
    assert headers["User-Agent"].startswith("Mozilla/5.0")
    assert "Cookie" not in headers


def test_espn_week_one_filter_is_unpadded(serve):
    calls = serve({"players": [_espn_entry(1, stats=[_espn_stat(19.2, week=1)])]})

    sources.espn_week(2026, 1)

    sent = json.loads(calls[0][1]["X-Fantasy-Filter"])
    assert sent["players"]["filterStatsForExternalIds"]["value"] == [20261]


def test_espn_season_keeps_adp_ranks_and_auction_value(serve):
    calls = serve({"players": [
        _espn_entry(
            1,
            stats=[_espn_stat(19.2, week=16), _espn_stat(280.0, week=0, split=0)],
            ownership={"averageDraftPosition": 7.5, "auctionValueAverage": 41.0,
                       "percentOwned": 99.9, "percentStarted": 98.4, "date": 1},
            ranks={"PPR": {"rank": 7, "auctionValue": 52, "published": True}}),
        _espn_entry(2, ownership={"averageDraftPosition": 120.0}),
        _espn_entry(3, ranks={"PPR": {"rank": 200, "auctionValue": 0}}),
        _espn_entry(4, ownership={"averageDraftPosition": 0.0}),
        _espn_entry(5),
    ]})

    players = sources.espn_season(2026)["players"]

    assert [p["id"] for p in players] == [1, 2, 3]
    assert players[0]["points"] == 280.0
    assert players[0]["ownership"] == {
        "averageDraftPosition": 7.5, "auctionValueAverage": 41.0,
        "percentOwned": 99.9, "percentStarted": 98.4}
    assert players[0]["ranks"] == {"PPR": {"rank": 7, "auctionValue": 52}}
    assert (players[1]["points"], players[1]["stats"], players[1]["ranks"]) == (None, {}, {})
    url, headers = calls[0]
    assert url.endswith("/seasons/2026/segments/0/leaguedefaults/3?view=kona_player_info")
    sent = json.loads(headers["X-Fantasy-Filter"])
    assert sent["players"]["filterStatsForExternalIds"]["value"] == [2026]


def test_espn_without_projections_is_an_empty_source(serve):
    serve({"players": [_espn_entry(1, ownership={"averageDraftPosition": 7.5})]})

    with pytest.raises(sources.EmptySourceError):
        sources.espn_season(2027)


@pytest.mark.parametrize("body", [{}, None])
@pytest.mark.parametrize("call", [
    lambda: sources.sleeper_season(2026),
    lambda: sources.sleeper_week(2026, 16),
    lambda: sources.espn_season(2026),
    lambda: sources.espn_week(2026, 16),
    lambda: sources.nfl_state(),
    lambda: sources.kickoffs(2026, 16),
    lambda: sources.draft("1"),
    lambda: sources.draft_picks("1"),
    lambda: sources.claims("1", [15]),
], ids=["sleeper_season", "sleeper_week", "espn_season", "espn_week", "nfl_state",
        "kickoffs", "draft", "draft_picks", "claims"])
def test_wrong_shape_is_an_empty_source(serve, body, call):
    serve(body)

    with pytest.raises(sources.EmptySourceError):
        call()


# -- kickoffs ---------------------------------------------------------------

def test_kickoffs_are_distinct_sorted_and_skip_placeholders(serve):
    def event(date, valid=True):
        return {"date": date, "competitions": [{"timeValid": valid}]}

    calls = serve({"events": [
        event("2026-12-27T21:25Z"),
        event("2026-12-27T18:00Z"),
        event("2026-12-27T18:00Z"),
        event("2026-12-28T05:00Z", valid=False),
    ]})

    assert sources.kickoffs(2026, 16) == [
        datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 27, 21, 25, tzinfo=timezone.utc),
    ]
    assert calls[0][0] == (
        "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
        "?seasontype=2&week=16&dates=2026")


# -- drafts and claims ------------------------------------------------------

def test_draft_requests_are_not_cached(serve):
    calls = serve({"draft_id": "55", "status": "drafting"})

    assert sources.draft("55") == {"draft_id": "55", "status": "drafting"}
    sources.draft("55")

    urls = [url for url, _ in calls]
    assert urls[0].startswith("https://api.sleeper.app/v1/draft/55?_=")
    assert urls[0] != urls[1]


def test_draft_picks_requests_are_not_cached(serve):
    calls = serve([])

    assert sources.draft_picks("55") == []
    sources.draft_picks("55")

    urls = [url for url, _ in calls]
    assert urls[0].startswith("https://api.sleeper.app/v1/draft/55/picks?_=")
    assert urls[0] != urls[1]


def test_claims_keep_losing_bids_and_the_reason(serve):
    lost = {
        "type": "waiver", "status": "failed", "transaction_id": "1", "creator": "9",
        "roster_ids": [2], "adds": {"12545": 2}, "drops": None,
        "settings": {"seq": 5, "waiver_bid": 1},
        "metadata": {"notes": "This player was claimed by another owner."},
        "created": 1789537287025, "status_updated": 1789563680867,
    }
    won = lost | {"status": "complete", "transaction_id": "2", "roster_ids": [3],
                  "adds": {"12545": 3}, "settings": None, "metadata": None}
    trade = lost | {"type": "trade", "status": "complete", "transaction_id": "3"}
    calls = serve([lost, won, trade], [])

    result = sources.claims("77", [15, 16])

    assert result["weeks"]["16"] == []
    first, second = result["weeks"]["15"]
    assert first == {
        "transaction_id": "1", "status": "failed", "roster_ids": [2],
        "adds": {"12545": 2}, "drops": None, "bid": 1, "seq": 5,
        "reason": "This player was claimed by another owner.",
        "created": 1789537287025, "status_updated": 1789563680867,
    }
    assert (second["transaction_id"], second["bid"], second["seq"], second["reason"]) == (
        "2", None, None, None)
    assert [url for url, _ in calls] == [
        "https://api.sleeper.app/v1/league/77/transactions/15",
        "https://api.sleeper.app/v1/league/77/transactions/16",
    ]
