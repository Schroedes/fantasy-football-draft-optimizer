"""Reads the NFL seasons the dynasty model learns from. The files are built by
scripts/build_nfl_history.py from nflverse data (CC BY 4.0)."""

from __future__ import annotations

import csv
import gzip
from datetime import date
from functools import lru_cache
from importlib.resources import files

import numpy as np

from ffdo.domain.models import DraftedPlayer, NflHistory

_INFO = ("player", "season", "position", "age", "years", "pick", "games")


def _rows(name: str) -> list[list[str]]:
    raw = (files("ffdo") / "data" / name).read_bytes()
    return list(csv.reader(gzip.decompress(raw).decode().splitlines()))


@lru_cache(maxsize=1)
def seasons() -> NflHistory:
    header, *rows = _rows("nfl_seasons.csv.gz")
    assert tuple(header[:len(_INFO)]) == _INFO
    columns = list(zip(*rows, strict=True))
    stats = np.array(columns[len(_INFO):], dtype=float)
    number = {name: np.array(columns[_INFO.index(name)], dtype=float)
              for name in ("season", "age", "years", "pick", "games")}
    return NflHistory(
        player=np.array(columns[0]), position=np.array(columns[2]),
        season=number["season"].astype(int), age=number["age"], years=number["years"],
        pick=number["pick"], games=number["games"],
        stats=dict(zip(header[len(_INFO):], stats, strict=True)))


@lru_cache(maxsize=1)
def players() -> dict[str, DraftedPlayer]:
    """By Sleeper id: recent players, with this year's rookies if the files
    were rebuilt since the NFL draft."""
    _, *rows = _rows("nfl_players.csv.gz")
    return {pid: DraftedPlayer(int(pick), date.fromisoformat(born) if born else None)
            for pid, pick, born in rows}
