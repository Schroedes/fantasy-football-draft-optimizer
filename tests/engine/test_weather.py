import pytest

from ffdo.domain.models import PlayerProfile
from ffdo.engine.weather import GameWeather, after_weather, points_kept

DRY = GameWeather(rain_mm=0.0, gust_mph=12.0)


def _profile(pid, position, team):
    return PlayerProfile(pid, "A", pid, position, team, 25, 3, None, True)


@pytest.mark.parametrize(("position", "rain", "gust", "kept"), [
    ("QB", 0, 20, 1.0),
    ("QB", 2, 0, 0.925),       # half the rain, half the loss
    ("WR", 4, 0, 0.85),
    ("TE", 20, 0, 0.85),       # no worse than the full effect
    ("WR", 0, 30, 0.925),
    ("QB", 9, 55, 0.70),
    ("RB", 9, 55, 0.90),       # gusts don't hurt the running game
    ("K", 9, 40, 0.85),        # nor rain a kicker
    ("DEF", 9, 55, 1.0),
])
def test_points_kept(position, rain, gust, kept):
    assert points_kept(position, GameWeather(rain, gust)) == pytest.approx(kept)


def test_only_teams_in_the_forecast_change_and_say_why():
    profiles = {"qb": _profile("qb", "QB", "PHI"), "rb": _profile("rb", "RB", "PHI"),
                "dome": _profile("dome", "QB", "MIN"), "free": _profile("free", "QB", None),
                "dry": _profile("dry", "QB", "GB")}
    points = dict.fromkeys(profiles, 20.0)
    adjusted, because = after_weather(
        points, profiles, {"PHI": GameWeather(5.7, 32.0), "GB": DRY})
    assert adjusted == pytest.approx(
        {"qb": 15.2, "rb": 18.0, "dome": 20.0, "free": 20.0, "dry": 20.0})
    assert because == {"qb": "rain and gusts of 32 mph", "rb": "rain"}
    assert points["qb"] == 20.0


def test_a_small_change_is_made_but_not_mentioned():
    adjusted, because = after_weather(
        {"qb": 20.0}, {"qb": _profile("qb", "QB", "GB")}, {"GB": GameWeather(0.4, 10.0)})
    assert adjusted["qb"] == pytest.approx(19.7)
    assert because == {}


def test_a_negative_projection_is_left_alone():
    adjusted, _ = after_weather(
        {"qb": -1.0}, {"qb": _profile("qb", "QB", "GB")}, {"GB": GameWeather(9.0, 50.0)})
    assert adjusted == {"qb": -1.0}
