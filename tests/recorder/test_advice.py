from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse

from ffdo.api import app as app_mod
from ffdo.recorder.advice import fetch_pages

A, B = "sleeper:L1:2026", "espn:77:2026"
LEDGERS = ("_LINEUP_LEDGER", "_TRADE_LEDGER", "_WAIVER_LEDGER", "_DRAFT_PICK_LEDGER")


def _ledgers():
    return {name: value for name, value in vars(app_mod).items()
            if re.fullmatch(r"_\w+_LEDGER", name)}


def _serve(monkeypatch, page):
    """Replace the app with one whose league pages are all answered by `page(key, name)`."""
    fake = FastAPI()

    @fake.get("/api/leagues/{league_key}/{name}")
    def answer(league_key: str, name: str):
        return page(league_key, name)

    monkeypatch.setattr(app_mod, "app", fake)


def test_pages_come_back_for_each_league(monkeypatch):
    _serve(monkeypatch, lambda key, name: {"league": key, "page": name})
    requests = [(A, "lineup"), (B, "lineup"), (A, "waivers"), (B, "waivers")]

    pages = fetch_pages(requests)

    assert pages == {(key, name): {"league": key, "page": name} for key, name in requests}


def test_a_key_with_reserved_characters_arrives_intact(monkeypatch):
    key = "sleeper:L 1?x#y%2F:2026"
    _serve(monkeypatch, lambda key, name: {"league": key})

    assert fetch_pages([(key, "lineup")]) == {(key, "lineup"): {"league": key}}


def test_a_failing_status_is_that_pages_value_and_carries_no_body(monkeypatch):
    def page(key, name):
        if key == A:
            raise HTTPException(502, detail="secret upstream text")
        return {"ok": True}

    _serve(monkeypatch, page)

    pages = fetch_pages([(A, "lineup"), (B, "lineup")])

    failure = pages[A, "lineup"]
    assert isinstance(failure, httpx.HTTPStatusError)
    assert failure.response.status_code == 502
    assert "secret" not in str(failure)
    assert pages[B, "lineup"] == {"ok": True}


def test_a_page_that_cannot_be_read_does_not_stop_the_others(monkeypatch):
    fake = FastAPI()

    @fake.get("/api/leagues/{league_key}/lineup")
    def answer(league_key: str):
        return PlainTextResponse("not json") if league_key == A else {"ok": True}

    monkeypatch.setattr(app_mod, "app", fake)

    pages = fetch_pages([(A, "lineup"), (B, "lineup")])

    assert isinstance(pages[A, "lineup"], ValueError)
    assert pages[B, "lineup"] == {"ok": True}


def test_every_ledger_the_app_uses_is_redirected(monkeypatch):
    real = _ledgers()
    assert set(real) >= set(LEDGERS)
    during = {}

    def page(key, name):
        during.update(_ledgers())
        return {}

    _serve(monkeypatch, page)
    fetch_pages([(A, "lineup")])

    assert set(during) == set(real)
    for name, ledger in during.items():
        assert ledger is not real[name], name
        assert type(ledger) is type(real[name])
        assert ledger._path.resolve() != real[name]._path.resolve()
    assert _ledgers() == real


def test_a_page_that_writes_and_crashes_leaves_nothing_behind(monkeypatch):
    real = _ledgers()
    used = []

    def page(key, name):
        ledger = app_mod._LINEUP_LEDGER
        used.append(ledger._path)
        ledger.record_if_absent(key, 2026, 16, {0: "p1"}, ("p2",))
        conn = ledger._connect()  # still open when the error leaves this frame
        conn.execute("SELECT 1")
        raise RuntimeError("boom")

    _serve(monkeypatch, page)

    pages = fetch_pages([(A, "lineup")])

    assert pages[A, "lineup"].response.status_code == 500
    assert not (Path("data") / "ffdo.db").exists()
    assert not used[0].parent.exists()
    assert _ledgers() == real


def test_ledgers_are_restored_when_fetching_is_interrupted(monkeypatch):
    real = _ledgers()

    async def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(httpx.AsyncClient, "get", interrupted)

    with pytest.raises(KeyboardInterrupt):
        fetch_pages([(A, "lineup")])

    assert _ledgers() == real


def test_a_ledger_that_no_longer_exists_is_an_error(monkeypatch):
    monkeypatch.delattr(app_mod, "_WAIVER_LEDGER")
    real = _ledgers()

    with pytest.raises(AttributeError):
        fetch_pages([(A, "lineup")])

    assert _ledgers() == real
