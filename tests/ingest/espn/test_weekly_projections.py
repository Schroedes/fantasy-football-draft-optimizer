import json
import time

import httpx
import pytest

from ffdo.domain.models import PlayerProfile
from ffdo.ingest.espn import weekly_projections


def _row(stats, *, source=1, split=1, season=2026, week=10):
    return {"statSourceId": source, "statSplitTypeId": split, "seasonId": season,
            "scoringPeriodId": week, "stats": stats}


def _entry(espn_id, name, position_id, rows):
    return {"player": {"id": espn_id, "fullName": name, "defaultPositionId": position_id,
                       "proTeamId": 1, "stats": rows}}


def _profile(player_id, name, position):
    first, last = name.split(" ", 1)
    return PlayerProfile(
        player_id=player_id, first_name=first, last_name=last, position=position,
        team="AAA", age=25, years_exp=3, injury_status=None, active=True)


def _parse(raw, *, espn_id_index=None, profiles=None):
    """Week 10's projections."""
    return weekly_projections.parse(
        raw, 2026, espn_id_index=espn_id_index or {}, profiles=profiles or {}).get(10, {})


def _transport(body, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, content=body)
    return httpx.MockTransport(handler)


def test_fetch_asks_for_every_weeks_projections_without_logging_in():
    seen = []
    players = weekly_projections.fetch(
        2026, transport=_transport(b'{"players": [{"player": {"id": 1}}]}', seen))

    assert players == [{"player": {"id": 1}}]
    (request,) = seen
    assert request.url.path.endswith("/seasons/2026/segments/0/leaguedefaults/3")
    assert request.url.params["view"] == "kona_player_info"
    assert json.loads(request.headers["X-Fantasy-Filter"]) == {"players": {
        "filterSlotIds": {"value": [0, 2, 4, 6]}, "limit": 1500,
        "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        "filterStatsForExternalIds": {"value": [
            *range(20261, 20270), *range(202610, 202619)]},
        "filterStatsForSourceIds": {"value": [1]},
        "filterRanksForScoringPeriodIds": {"value": [1]}}}
    assert request.headers["User-Agent"].startswith("Mozilla/5.0")
    assert "Cookie" not in request.headers


@pytest.mark.parametrize("body", [b'{}', b'{"players": null}', b'[]'])
def test_fetch_rejects_a_payload_without_a_players_list(body):
    with pytest.raises(RuntimeError):
        weekly_projections.fetch(2026, transport=_transport(body))


def test_fetch_raises_on_an_error_status():
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        weekly_projections.fetch(2026, transport=transport)


def test_fetch_gives_up_on_a_body_that_trickles_past_the_deadline():
    def trickle():
        yield b'{"players": ['
        for _ in range(20):
            time.sleep(0.02)
            yield b" "
        yield b"]}"

    with pytest.raises(httpx.TimeoutException):
        weekly_projections.fetch(
            2026, deadline_seconds=0.05, transport=_transport(trickle()))


def test_fetch_gives_up_on_a_server_slow_to_answer():
    """Nothing has arrived yet, so there is no body to time."""
    def handler(request):
        time.sleep(0.5)
        return httpx.Response(200, content=b'{"players": []}')

    started = time.monotonic()
    with pytest.raises(httpx.ReadTimeout):
        weekly_projections.fetch(
            2026, deadline_seconds=0.05, transport=httpx.MockTransport(handler))

    assert time.monotonic() - started < 0.3


@pytest.mark.parametrize("breaks, attempts", [(1, 2), (5, 2)])
def test_fetch_tries_once_more_when_the_connection_breaks_partway(breaks, attempts):
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) <= breaks:
            raise httpx.RemoteProtocolError("peer closed connection")
        return httpx.Response(200, content=b'{"players": []}')

    def _fetch():
        return weekly_projections.fetch(2026, transport=httpx.MockTransport(handler))

    if breaks < attempts:
        assert _fetch() == []
    else:
        with pytest.raises(httpx.RemoteProtocolError):
            _fetch()
    assert len(seen) == attempts


def test_fetch_passes_on_the_requests_own_error():
    error = httpx.ConnectError("no route")

    def handler(request):
        raise error

    with pytest.raises(httpx.ConnectError) as raised:
        weekly_projections.fetch(2026, transport=httpx.MockTransport(handler))

    assert raised.value is error


def test_parse_reads_only_this_seasons_weekly_projection_rows():
    raw = [_entry(9001, "W R", 3, [
        _row({"53": 90.0}, split=0, week=0),   # season projection
        _row({"53": 80.0}, source=0),          # actual
        _row({"53": 70.0}, week=9),            # another week
        _row({"53": 60.0}, season=2025),       # another season
        _row({"53": 6.5, "42": 80, "43": 0.5, "999": 3.0}),
    ])]

    out = weekly_projections.parse(raw, 2026, espn_id_index={"p_wr": "9001"}, profiles={})

    assert {week: list(players) for week, players in out.items()} == {9: ["p_wr"], 10: ["p_wr"]}
    assert out[9]["p_wr"].stats == {"rec": 70.0}
    wr = out[10]["p_wr"]
    assert (wr.player_id, wr.season, wr.week) == ("p_wr", 2026, 10)
    assert wr.stats == {"rec": 6.5, "rec_yd": 80.0, "rec_td": 0.5}


def test_parse_matches_by_name_and_position_without_an_espn_id():
    raw = [_entry(9002, "Sam Runner Jr.", 2, [_row({"24": 70.0})])]

    out = _parse(raw, profiles={"p_rb": _profile("p_rb", "Sam Runner", "RB")})

    assert out["p_rb"].stats == {"rush_yd": 70.0}


def test_parse_keeps_the_first_of_two_entries_matching_one_player():
    """ESPN's list is ordered by ownership, so a later entry that only shares
    the name is the less likely match."""
    raw = [_entry(1, "Sam Runner", 2, [_row({"24": 70.0})]),
           _entry(2, "Sam Runner", 2, [_row({"24": 3.0})])]

    out = _parse(raw, profiles={"p_rb": _profile("p_rb", "Sam Runner", "RB")})

    assert out["p_rb"].stats == {"rush_yd": 70.0}

    # An entry Sleeper knows by ESPN id beats a more owned one known only by name.
    profiles = {"p_rb": _profile("p_rb", "Sam Runner", "RB")}
    out = _parse(raw, espn_id_index={"p_rb": "2"}, profiles=profiles)

    assert out["p_rb"].stats == {"rush_yd": 3.0}

    # Even when it has no projection this week: the namesake's isn't his.
    raw[1] = _entry(2, "Sam Runner", 2, [])

    assert _parse(raw, espn_id_index={"p_rb": "2"}, profiles=profiles) == {}


def test_parse_skips_kickers_and_entries_it_cannot_read():
    raw = [
        _entry(1, "K Icker", 5, [_row({"24": 1.0})]),
        {"player": {"id": 2, "fullName": "No Stats", "defaultPositionId": 2}},
        _entry(3, "Null Stats", 2, None),
        _entry(4, "Odd Row", 2, ["nonsense"]),
        _entry(5, "Odd Values", 2, [_row(None)]),
        {"player": "nonsense"},
        "nonsense",
    ]
    index = {f"p{n}": str(n) for n in range(1, 6)}

    assert _parse(raw, espn_id_index=index) == {}


def test_parse_does_not_log_each_unmatched_free_agent(caplog):
    raw = [_entry(1, "Nobody Known", 2, [_row({"24": 1.0})])]

    assert _parse(raw) == {}
    assert caplog.records == []
