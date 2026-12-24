"""Forecasts a player's next five seasons from every NFL season since 1999.

`DynastyModel` scores all those seasons with a league's own settings, then
learns what players like him went on to do: how good he is, his age, how early
he was drafted, how much he plays and what he has done before. It predicts
points above a replacement starter in each later season. A player who got hurt,
lost his job or retired counts as zero, so all of that is in the forecast, and
so is a backup's chance of taking over.

It is a ridge regression per position and season ahead, on a few bent lines per
input. A boosted-tree model and a nearest-neighbour one did no better on past
seasons. See docs/superpowers/specs/2026-12-24-dynasty-model-design.md.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date

import numpy as np

from ffdo.domain.constants import is_offense_scoring_key
from ffdo.domain.models import (
    DraftedPlayer, NflHistory, PlayerProfile, SeasonStatLine,
)
from ffdo.engine.scoring import score_stats

SEASONS_AHEAD = 5
GAMES = 17                # every season is put on this length
WINDOW = 20               # seasons to learn from
RIDGE = 30.0
UNDRAFTED = 262
# A player's level is a weighted average, in games: this season, the last two
# at these weights, and 3 games of what his draft spot suggests.
LAST_SEASON, SEASON_BEFORE, DRAFT_GAMES = 0.4, 0.15, 3.0
# The share of games a starter usually plays, assumed before a season starts.
USUAL_SHARE = 0.9


@dataclass(frozen=True, slots=True)
class Inputs:
    """What the model knows about players, one entry each. Points per game are
    a multiple of a replacement starter's, so 1.0 is one."""
    points: np.ndarray       # per game this season
    share: np.ndarray        # share of this season's games played
    points_1: np.ndarray     # the season before, 0 if none
    share_1: np.ndarray
    points_2: np.ndarray     # and the one before that
    share_2: np.ndarray
    best: np.ndarray         # best season so far, this one included
    age: np.ndarray
    years: np.ndarray
    pick: np.ndarray

    def take(self, rows: np.ndarray) -> Inputs:
        return Inputs(**{f.name: getattr(self, f.name)[rows] for f in fields(self)})


def _level(x: Inputs, log_pick: np.ndarray) -> np.ndarray:
    now = x.share * GAMES
    last, before = x.share_1 * GAMES * LAST_SEASON, x.share_2 * GAMES * SEASON_BEFORE
    drafted_like = np.interp(log_pick, [np.log(4), np.log(UNDRAFTED + 3)], [0.8, 0.2])
    return ((x.points * now + x.points_1 * last + x.points_2 * before + drafted_like * DRAFT_GAMES)
            / (now + last + before + DRAFT_GAMES))


def _terms(x: Inputs) -> np.ndarray:
    """The regression's columns. `past(v, k)` bends a line at k."""
    def past(values, knot):
        return np.maximum(0.0, values - knot)

    pick = np.log(np.where(x.pick > 0, x.pick, UNDRAFTED) + 3)
    level = np.clip(_level(x, pick), 0, 3)
    age = np.clip(x.age, 21, 41)
    years = np.clip(x.years, 0, 3)
    best = np.clip(x.best, 0, 3)
    return np.column_stack([
        level, past(level, 0.6), past(level, 1.0), past(level, 1.4),
        past(age, 24), past(age, 27), past(age, 30), past(age, 33),
        pick, years, x.share, best, past(best, 1.0), np.clip(x.points_1, 0, 3),
        level * past(age, 24), level * past(age, 27), level * past(age, 30),
        level * pick, pick * years, level * x.share, past(level, 1.0) * past(age, 27),
    ])


@dataclass(frozen=True, slots=True)
class _Line:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray
    base: float

    @classmethod
    def fit(cls, terms: np.ndarray, target: np.ndarray) -> _Line:
        mean, scale = terms.mean(0), terms.std(0) + 1e-9
        z, base = (terms - mean) / scale, float(target.mean())
        weights = np.linalg.solve(z.T @ z + RIDGE * np.eye(z.shape[1]), z.T @ (target - base))
        return cls(mean, scale, weights, base)

    def predict(self, terms: np.ndarray) -> np.ndarray:
        return np.maximum(0.0, (terms - self.mean) / self.scale @ self.weights + self.base)


def _score(history: NflHistory, weights: Mapping[str, float]) -> np.ndarray:
    points = np.zeros(len(history.season))
    for key, weight in weights.items():
        position = key.removeprefix("bonus_rec_").upper()
        if key.startswith("bonus_rec_") and position in ("RB", "WR", "TE"):
            points += float(weight) * history.stats["rec"] * (history.position == position)
        elif key in history.stats and is_offense_scoring_key(key):
            points += float(weight) * history.stats[key]
    return points


class DynastyModel:
    def __init__(
        self, history: NflHistory, scoring: Mapping[str, float], starters: Mapping[str, int],
        *, known_through: int | None = None,
    ) -> None:
        """`starters` is how many players of each position start in the league.
        `known_through` hides every later season, to test on the past."""
        self.scoring = scoring
        self.last_season = int(history.season.max())
        now = min(self.last_season, known_through or self.last_season)
        length = np.where(history.season < 2021, 16, 17)
        points = _score(history, scoring)
        per_game = points / np.maximum(history.games, 1)

        self._replacement: dict[tuple[int, str], float] = {}
        line = np.ones(len(points))
        for season in np.unique(history.season):
            for position, count in starters.items():
                rows = (history.season == season) & (history.position == position)
                regulars = np.sort(per_game[rows & (history.games >= length / 2)])[::-1]
                if len(regulars):
                    level = max(0.1, regulars[min(max(count, 1), len(regulars)) - 1])
                    self._replacement[int(season), position] = level
                    line[rows] = level
        self._above = np.maximum(0.0, points - line * history.games) * GAMES / length

        self._row = {key: i for i, key in enumerate(
            zip(history.player.tolist(), history.season.tolist(), strict=True))}
        ratio, share = per_game / line, history.games / length
        best = np.where(history.games > 0, ratio, 0.0)
        for i in range(1, len(best)):
            if history.player[i] == history.player[i - 1]:
                best[i] = max(best[i], best[i - 1])
        self._ratio, self._share, self._best = ratio, share, best

        def lag(values, seasons):
            rows = self._rows(history, seasons)
            return np.where(rows >= 0, values[rows], 0.0)

        self.inputs = Inputs(
            ratio, share, lag(ratio, -1), lag(share, -1), lag(ratio, -2), lag(share, -2),
            best, history.age, history.years, history.pick)
        terms = _terms(self.inputs)
        self._lines: dict[str, list[_Line]] = {}
        for position in starters:
            self._lines[position] = []
            for ahead in range(1, SEASONS_AHEAD + 1):
                learn = ((history.position == position) & (history.season + ahead <= now)
                         & (history.season >= now - WINDOW))
                self._lines[position].append(
                    _Line.fit(terms[learn], lag(self._above, ahead)[learn]))

    def _rows(self, history: NflHistory, seasons: int) -> np.ndarray:
        return np.array([self._row.get(key, -1) for key in zip(
            history.player.tolist(), (history.season + seasons).tolist(), strict=True)])

    def predict(self, position: str, inputs: Inputs) -> np.ndarray:
        """Points above a replacement starter: a row per player, a column for
        each of the next five seasons."""
        terms = _terms(inputs)
        return np.column_stack([line.predict(terms) for line in self._lines[position]])

    def _past(
        self, player_id: str, position: str, season: int, lines: Sequence[SeasonStatLine],
    ) -> tuple[float, float]:
        """(points per game, share of games) in a past season. Falls back on
        Sleeper's stats for one that isn't in the history yet."""
        row = self._row.get((player_id, season))
        if row is not None:
            return float(self._ratio[row]), float(self._share[row])
        for line in lines:
            if line.season == season and line.games_played:
                level = self._replacement[min(season, self.last_season), position]
                per_game = score_stats(line.stats, self.scoring) / line.games_played
                return per_game / level, min(1.0, line.games_played / GAMES)
        return 0.0, 0.0

    def outlook(
        self,
        players: Mapping[str, tuple[float, float]],
        profiles: Mapping[str, PlayerProfile],
        drafted: Mapping[str, DraftedPlayer],
        history: Mapping[str, Sequence[SeasonStatLine]],
        season: int,
    ) -> dict[str, list[float]]:
        """Points above a replacement starter in each of the five seasons after
        `season`. `players` gives this season's (points as a multiple of a
        replacement starter's, share of games). Leaves out anyone whose age or
        position isn't known."""
        out: dict[str, list[float]] = {}
        by_position: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
        for pid, (points, share) in players.items():
            profile = profiles[pid]
            known = drafted.get(pid)
            if known and known.born:
                age = (date(season, 12, 31) - known.born).days / 365.25
            elif profile.age is not None:
                age = profile.age + 0.5  # Sleeper only has whole years
            else:
                continue
            if profile.position not in self._lines:
                continue
            lines = history.get(pid, ())
            last = self._past(pid, profile.position, season - 1, lines)
            before = self._past(pid, profile.position, season - 2, lines)
            years = profile.years_exp or 0
            if years >= 2 and not (share or last[1] or before[1]):
                out[pid] = [0.0] * SEASONS_AHEAD  # gone; the model never saw anyone this long
                continue
            earlier = [self._best[row] for back in range(1, 4)
                       if (row := self._row.get((pid, season - back))) is not None]
            best = max([points if share > 0 else 0.0, last[0], before[0], *earlier])
            by_position.setdefault(profile.position, []).append((pid, (
                points, share, *last, *before, best, age, years,
                known.pick if known else 0)))
        for position, rows in by_position.items():
            columns = np.array([values for _, values in rows], dtype=float).T
            for (pid, _), forecast in zip(rows, self.predict(position, Inputs(*columns)),
                                          strict=True):
                out[pid] = forecast.tolist()
        return out
