import httpx

from ffdo.ingest.client import PROJECTIONS, SleeperClient
from ffdo.ingest.sleeper import weekly_projections


def _client(handler):
    return SleeperClient(base_delay=0, transport=httpx.MockTransport(handler))


def test_fetch_hits_the_week_scoped_url_with_position_filters():
    seen_urls = []

    def handler(request):
        seen_urls.append(str(request.url))
        return httpx.Response(200, json=[])

    weekly_projections.fetch(_client(handler), 2026, 10)
    assert len(seen_urls) == 1
    url = seen_urls[0]
    assert url.startswith(f"{PROJECTIONS}/2026/10?")
    for pos in ("QB", "RB", "WR", "TE", "DEF", "K"):
        assert f"position%5B%5D={pos}" in url or f"position[]={pos}" in url


def test_fetch_parses_stats_into_weekly_projection():
    def handler(request):
        return httpx.Response(200, json=[
            {"player_id": "p1", "stats": {"pass_yd": 260.0, "pass_td": 2.0}},
        ])

    out = weekly_projections.fetch(_client(handler), 2026, 10)
    assert out["p1"].player_id == "p1"
    assert out["p1"].season == 2026
    assert out["p1"].week == 10
    assert out["p1"].stats == {"pass_yd": 260.0, "pass_td": 2.0}


def test_fetch_drops_a_row_with_no_player_id():
    def handler(request):
        return httpx.Response(200, json=[{"stats": {"pass_yd": 260.0}}])

    assert weekly_projections.fetch(_client(handler), 2026, 10) == {}


def test_fetch_drops_a_row_with_only_gp_and_no_real_projection():
    def handler(request):
        return httpx.Response(200, json=[
            {"player_id": "p1", "stats": {"gp": 1.0}},
        ])

    assert weekly_projections.fetch(_client(handler), 2026, 10) == {}


def test_fetch_ignores_boolean_stat_values():
    def handler(request):
        return httpx.Response(200, json=[
            {"player_id": "p1", "stats": {"pass_yd": 260.0, "some_flag": True}},
        ])

    out = weekly_projections.fetch(_client(handler), 2026, 10)
    assert "some_flag" not in out["p1"].stats


def test_fetch_news_reads_every_player_the_feed_knows_projected_or_not():
    def handler(request):
        return httpx.Response(200, json=[
            {"player_id": "out", "stats": {}, "player": {"injury_status": "Out"}},
            {"player_id": "fit", "stats": {"rec": 1.0}, "player": {"injury_status": None}},
            {"player_id": "unknown", "stats": {"rec": 1.0}},
        ])

    assert weekly_projections.fetch_news(_client(handler), 2026, 10).injuries == {
        "out": "Out", "fit": None}


def test_fetch_news_never_asks_for_the_same_url_twice():
    """Sleeper's CDN keeps an answer for ten minutes, too long before kickoff."""
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=[])

    client = _client(handler)
    weekly_projections.fetch_news(client, 2026, 10)
    weekly_projections.fetch_news(client, 2026, 10)
    assert len(set(seen)) == 2


def _news(rows):
    return weekly_projections.fetch_news(
        _client(lambda request: httpx.Response(200, json=rows)), 2026, 10)


def _team(n, team="HOU"):
    return [{"player_id": f"{team}{i}", "stats": {"rec_yd": 10.0}, "player": {"team": team}}
            for i in range(n)]


def test_fetch_news_notices_a_player_left_out_of_his_teams_projections():
    """Draft positions stay in the feed for a player who won't be playing."""
    benched = {"player_id": "p1", "stats": {"adp_dd_ppr": 1000.0}, "player": {"team": "HOU"}}
    assert _news([*_team(12), benched]).unprojected == {"p1"}


def test_fetch_news_blames_the_feed_when_the_whole_team_is_missing():
    gone = {"player_id": "p1", "stats": {}, "player": {"team": "HOU"}}
    assert _news([*_team(12, "PHI"), *_team(3), gone]).unprojected == frozenset()
