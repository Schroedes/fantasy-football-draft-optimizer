from ffdo.ingest.sleeper import historical_weekly_stats


class _FakeClient:
    def __init__(self, payload):
        self._payload = payload

    def get_json(self, url):
        assert "/stats/nfl/regular/2025/6" in url
        return self._payload


def test_fetch_parses_numeric_stats_only():
    client = _FakeClient({
        "p1": {"pts_half_ppr": 14.2, "rec_yd": 55, "player_active": True},
        "p2": "not a dict",
    })
    result = historical_weekly_stats.fetch(client, 2025, 6)
    assert result == {"p1": {"pts_half_ppr": 14.2, "rec_yd": 55.0}}


def test_fetch_returns_empty_for_a_bye_week_player_with_no_stats():
    client = _FakeClient({"p1": {}})
    result = historical_weekly_stats.fetch(client, 2025, 6)
    assert result == {"p1": {}}


class _WeeksClient:
    def __init__(self, weeks):
        self._weeks, self.calls = weeks, []

    def get_json(self, url):
        self.calls.append(url)
        return self._weeks[int(url.rsplit("/", 1)[1])]


def test_season_to_date_sums_each_players_stats_over_the_weeks():
    client = _WeeksClient({
        1: {"p1": {"rec": 4, "rec_yd": 50}},
        2: {"p1": {"rec": 2, "rec_td": 1}, "p2": {"rush_yd": 30}},
    })

    result = historical_weekly_stats.season_to_date(client, 2025, 2)

    assert result == {"p1": {"rec": 6.0, "rec_yd": 50.0, "rec_td": 1.0},
                      "p2": {"rush_yd": 30.0}}
    assert [url.split("/regular/")[1] for url in client.calls] == ["2025/1", "2025/2"]


def test_season_to_date_makes_no_request_before_the_first_week():
    client = _WeeksClient({})
    assert historical_weekly_stats.season_to_date(client, 2025, 0) == {}
    assert client.calls == []
