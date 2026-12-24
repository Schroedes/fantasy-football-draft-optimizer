from __future__ import annotations

import pytest

from ffdo import recorder
from ffdo.api import app as app_mod
from ffdo.api.store import LeagueStore
from ffdo.recorder import sources


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    """No test here may touch the real data folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app_mod, "_STORE", LeagueStore(tmp_path / "data" / "ffdo.db"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No test here may reach the network; tests that fetch patch this again."""

    def refuse(url, headers=None):
        raise AssertionError(f"unpatched fetch: {url}")

    monkeypatch.setattr(sources, "fetch_json", refuse)


@pytest.fixture
def real_app(monkeypatch):
    """The real app, without the recorder that create_app() may install itself.

    That one would have the real path and start real processes, and it would win
    over a test's own, because only the first one installed counts.
    """
    with monkeypatch.context() as patched:
        patched.setattr(recorder, "install", lambda *args, **kwargs: None)
        return app_mod.create_app()
