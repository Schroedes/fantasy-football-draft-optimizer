"""A value loaded in the background, for slow extras a live page can do without."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

_log = logging.getLogger(__name__)


class BackgroundValue:
    """Keeps what `load` returns and refreshes it on a thread of its own.

    `get` returns the last good value, however old, or None. Only while there
    has never been one does it wait for the load, and then briefly. A failed
    load is logged and tried again after `retry_seconds`.
    """

    def __init__(self, load: Callable[[], Any], name: str, *, ttl_seconds: float,
                 retry_seconds: float,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._load = load
        self._name = name
        self._ttl = ttl_seconds
        self._retry = retry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._value: Any = None
        self._has_value = False
        self._due = float("-inf")
        self._running = False
        self._done = threading.Event()

    def get(self, *, wait: float) -> Any:
        with self._lock:
            if not self._running and self._clock() >= self._due:
                self._running = True
                self._done = threading.Event()
                threading.Thread(target=self._refresh, daemon=True, name=self._name).start()
            done = self._done
        if not self._has_value:
            done.wait(wait)
        return self._value

    def _refresh(self) -> None:
        pause = self._retry
        try:
            self._value = self._load()
            self._has_value = True
            pause = self._ttl
        except Exception as exc:  # whatever went wrong, the page works without it
            _log.warning("Could not load %s: %s: %s", self._name, type(exc).__name__, exc)
        finally:
            with self._lock:
                self._due = self._clock() + pause
                self._running = False
            self._done.set()
