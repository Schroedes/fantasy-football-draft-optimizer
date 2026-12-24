"""The recorder's command line: `python -m ffdo.recorder`."""

from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ffdo.api.store import LeagueStore
from ffdo.recorder import runner
from ffdo.recorder.advice import fetch_pages
from ffdo.recorder.store import RECORDINGS_PATH, RecordingStore

_USAGE = "usage: python -m ffdo.recorder run | draft <league_key> | status | export <file>"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _leagues_path() -> Path:
    return Path("data") / "ffdo.db"


def _check_disk(store: RecordingStore) -> None:
    """Fail if nothing can be saved, as on a full disk.

    What went wrong could not be noted then either, so the exit code has to tell.
    """
    store.cache_put("last_command", True)


def _run() -> int:
    store = RecordingStore(RECORDINGS_PATH)
    leagues = LeagueStore(_leagues_path()).list()
    jobs = runner.check(store, leagues, _now())
    saved = runner.run(store, leagues, jobs, advise=fetch_pages, now=_now)
    print(f"{len(jobs)} recordings due, {saved} saved")
    _check_disk(store)
    return 0


def _draft(league_key: str) -> int:
    league = LeagueStore(_leagues_path()).get(league_key)
    if league is None:
        print(f"No tracked league {league_key}", file=sys.stderr)
        return 2
    store = RecordingStore(RECORDINGS_PATH)
    saved = runner.snapshot_for_draft(store, league, _now())
    print(f"{saved} saved")
    _check_disk(store)
    return 0


def _status() -> int:
    store = RecordingStore(RECORDINGS_PATH)
    recordings, problems = store.index(), store.problems()
    if not recordings:
        print("Nothing recorded yet.")
    else:
        for kind, count in sorted(Counter(r.kind for r in recordings).items()):
            print(f"{kind}: {count}")
        print(f"Last saved: {recordings[0].captured_at}")
    if problems:
        print("Problems:")
        for p in problems:
            print(f"  {p.kind} {p.slot} {p.source}: {p.status} ({p.detail})")
    return 0


def _export(file: str) -> int:
    from ffdo.recorder import export

    try:
        export.build_export(RECORDINGS_PATH, _leagues_path(), Path(file))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    match sys.argv[1:] if argv is None else argv:
        case ["run"]:
            return _run()
        case ["draft", league_key]:
            return _draft(league_key)
        case ["status"]:
            return _status()
        case ["export", file]:
            return _export(file)
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
