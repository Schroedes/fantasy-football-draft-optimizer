"""Isolates every test in tests/api/ from whatever `data/ffdo.db` may or may
not exist on disk in the CWD the suite happens to run from.

`ffdo.api.app._STORE` is a module-level `LeagueStore` pointed at
`data/ffdo.db` (with the one-shot `session.json` migration wired in) so the
free functions built on it -- `_load_league()` above all -- work with no app
instance in hand. Without this fixture, any test that hits a league-scoped
endpoint would silently read (and write!) the real store the moment anyone
follows this repo's own connect flow locally. Autouse + function-scoped keeps
every test pointed at a throwaway store backed by pytest's `tmp_path`,
regardless of whether it also does its own
`monkeypatch.setattr(app_mod, "_STORE", ...)`.

The history ledgers are module-level objects on that same file, and endpoints
record to them as a side effect of a GET, so they are redirected here too.
tests/api/test_database_isolation.py fails if a new one is added and missed.

Note the deliberate absence of `legacy_session_path=` here: the migration is a
production-startup concern, tested directly in tests/api/test_store.py, and
wiring it into every API test would make each one's behavior depend on a
`session.json` that may or may not exist in the CWD -- exactly the coupling
this fixture exists to remove.
"""

from __future__ import annotations

import httpx
import pytest

from ffdo.api import app as app_mod
from ffdo.api.draft_pick_ledger import DraftPickLedger
from ffdo.api.lineup_ledger import LineupLedger
from ffdo.api.store import LeagueStore
from ffdo.api.trade_ledger import TradeLedger
from ffdo.api.waiver_ledger import WaiverLedger


@pytest.fixture(autouse=True)
def _isolated_store(monkeypatch, tmp_path):
    db = tmp_path / "ffdo.db"
    monkeypatch.setattr(app_mod, "_STORE", LeagueStore(db))
    monkeypatch.setattr(app_mod, "_LINEUP_LEDGER", LineupLedger(db))
    monkeypatch.setattr(app_mod, "_TRADE_LEDGER", TradeLedger(db))
    monkeypatch.setattr(app_mod, "_WAIVER_LEDGER", WaiverLedger(db))
    monkeypatch.setattr(app_mod, "_DRAFT_PICK_LEDGER", DraftPickLedger(db))


@pytest.fixture(autouse=True)
def _no_live_schedule_fetch(monkeypatch):
    """The season view loads bye weeks from nflverse. Tests must not reach the
    network, so by default the source is "down" and the built-in table is used."""
    def _down():
        raise httpx.ConnectError("network is off in tests")
    monkeypatch.setattr(app_mod, "_fetch_schedule_csv", _down)


@pytest.fixture(autouse=True)
def _no_live_practice_reports(monkeypatch):
    """Same for nflverse's injury reports."""
    def _down(season):
        raise httpx.ConnectError("network is off in tests")
    monkeypatch.setattr("ffdo.ingest.practice_reports.fetch", _down)


@pytest.fixture(autouse=True)
def _no_live_espn_projections(monkeypatch):
    """Same for ESPN's public weekly projections: "down" by default, which
    leaves Sleeper's numbers as they are."""
    def _down(season):
        raise httpx.ConnectError("network is off in tests")
    monkeypatch.setattr("ffdo.ingest.espn.weekly_projections.fetch", _down)


@pytest.fixture(autouse=True)
def _no_live_dynasty_market(monkeypatch):
    """Same for RosterAudit's dynasty market values: "down" by default."""
    def _down(*, te_premium):
        raise httpx.ConnectError("network is off in tests")
    monkeypatch.setattr("ffdo.ingest.rosteraudit.fetch", _down)


@pytest.fixture(autouse=True)
def _no_live_weather(monkeypatch):
    """Same for the forecast: "down" by default, which changes no projection."""
    def _down(games):
        raise httpx.ConnectError("network is off in tests")
    monkeypatch.setattr("ffdo.ingest.weather.fetch", _down)
