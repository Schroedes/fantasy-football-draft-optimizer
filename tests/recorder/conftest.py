from __future__ import annotations

import pytest

from ffdo.api import app as app_mod
from ffdo.api.store import LeagueStore


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    """No test here may touch the real data folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app_mod, "_STORE", LeagueStore(tmp_path / "data" / "ffdo.db"))
