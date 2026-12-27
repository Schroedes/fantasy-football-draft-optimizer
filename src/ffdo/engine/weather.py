"""What rain and strong gusts do to this week's projections.

The projections already carry some of the weather, so these numbers are what
was still missing from them: how far players in wet or gusty games fell short
of the Sleeper and ESPN average. Cold and steady wind on their own didn't add
anything clear. Defenses do better in bad weather, but too unevenly to use.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ffdo.domain.models import PlayerProfile

# scripts/fit_weather.py, seasons 2018 to 2026: the share of his points a
# player loses in the full effect, from (rain, gusts).
_LOSS: Final[dict[str, tuple[float, float]]] = {
    "QB": (0.15, 0.15),
    "WR": (0.15, 0.15),
    "TE": (0.15, 0.15),
    "RB": (0.10, 0.0),
    "K": (0.0, 0.15),
}
_FULL_RAIN_MM = 4.0            # over the three hours from kickoff
_GUSTS_FROM, _GUSTS_FULL = 20.0, 40.0    # mph, an hour into the game
_WORTH_A_NOTE = 0.03


@dataclass(frozen=True, slots=True)
class GameWeather:
    rain_mm: float      # over the three hours from kickoff
    gust_mph: float     # an hour into the game


def points_kept(position: str, weather: GameWeather) -> float:
    """The share of his projection a player keeps in this weather, up to 1."""
    from_rain, from_gusts = _LOSS.get(position, (0.0, 0.0))
    rain = min(max(weather.rain_mm / _FULL_RAIN_MM, 0.0), 1.0)
    gusts = min(max((weather.gust_mph - _GUSTS_FROM) / (_GUSTS_FULL - _GUSTS_FROM), 0.0), 1.0)
    return 1.0 - from_rain * rain - from_gusts * gusts


def _cause(position: str, weather: GameWeather) -> str:
    dry = GameWeather(0.0, weather.gust_mph)
    calm = GameWeather(weather.rain_mm, 0.0)
    rain = points_kept(position, calm) < 1.0 - _WORTH_A_NOTE / 2
    gusts = points_kept(position, dry) < 1.0 - _WORTH_A_NOTE / 2
    wind = f"gusts of {round(weather.gust_mph)} mph"
    if rain and gusts:
        return f"rain and {wind}"
    return "rain" if rain else wind


def after_weather(
    points: Mapping[str, float],
    profiles: Mapping[str, PlayerProfile],
    by_team: Mapping[str, GameWeather],
) -> tuple[dict[str, float], dict[str, str]]:
    """(`points` with the forecast priced in, why for whoever loses enough of
    his to mention). `by_team` has only the teams playing outdoors soon."""
    adjusted, because = dict(points), {}
    for pid, before in points.items():
        weather = by_team.get(profiles[pid].team or "")
        if weather is None or before <= 0:
            continue
        kept = points_kept(profiles[pid].position, weather)
        adjusted[pid] = before * kept
        if kept <= 1.0 - _WORTH_A_NOTE:
            because[pid] = _cause(profiles[pid].position, weather)
    return adjusted, because
