"""Asks the app for the same advice pages a user would see.

Viewing a page writes to the app's ledgers, which track what the user was told.
The recorder is not the user, so the ledgers point at throwaway files meanwhile.
That swaps module globals, so call this only where nothing else is serving the
app: the recorder's own process.
"""

from __future__ import annotations

import asyncio
import gc
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

_LEDGERS = ("_LINEUP_LEDGER", "_TRADE_LEDGER", "_WAIVER_LEDGER", "_DRAFT_PICK_LEDGER")


async def _get(app: Any, requests: list[tuple[str, str]]) -> dict[tuple[str, str], Any]:
    """One page after another, so that the app's caches are shared."""
    pages: dict[tuple[str, str], Any] = {}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://recorder") as client:
        for league_key, page in requests:
            try:
                response = await client.get(f"/api/leagues/{quote(league_key, safe='')}/{page}")
                if response.status_code == 200:
                    pages[league_key, page] = response.json()
                else:
                    # The status only: a body can hold identities.
                    pages[league_key, page] = httpx.HTTPStatusError(
                        f"status {response.status_code}",
                        request=response.request, response=response)
            except Exception as exc:
                # A traceback would keep its frames' ledger connections open.
                pages[league_key, page] = exc.with_traceback(None)
    return pages


def fetch_pages(requests: list[tuple[str, str]]) -> dict[tuple[str, str], Any]:
    """For each (league_key, page), the page's body or the exception it caused."""
    # Imported here: only an advice run needs the app and everything it loads.
    from ffdo.api import app as app_mod

    real = {name: getattr(app_mod, name) for name in _LEDGERS}
    # Windows won't delete an open file, and a leftover one is not worth losing the pages over.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            for name, ledger in real.items():
                setattr(app_mod, name, type(ledger)(Path(folder) / "ledgers.db"))
            return asyncio.run(_get(app_mod.app, requests))
        finally:
            for name, ledger in real.items():
                setattr(app_mod, name, ledger)
            gc.collect()  # the ledgers leave closing connections to the collector
