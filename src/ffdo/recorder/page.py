"""The /recordings page: what was saved and what was not, for someone who is no developer."""

from __future__ import annotations

import errno
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

from ffdo.recorder.drafts import Auction, auctions
from ffdo.recorder.runner import describe
from ffdo.recorder.store import Problem, Recording, set_aside_files

if TYPE_CHECKING:
    from ffdo.recorder.web import Recorder

_PROBLEMS_FOR = timedelta(days=14)
_SHOWN = 50

_KINDS = {
    "season_projections": "Season projections and draft rankings",
    "weekly_projections": "Weekly projections",
    "lineup": "Lineup advice",
    "waivers": "Waiver advice",
    "claims": "Waiver claims",
    "draft_board": "Draft advice",
    "draft_picks": "Final draft picks",
    "lineup_seen": "Lineup page you opened",
    "waivers_seen": "Waiver page you opened",
    "league_settings": "League settings",
    "nfl_state": "NFL season calendar",
    "kickoffs": "Game times",
}
_PAGES = {
    "board": _KINDS["draft_board"],
    "board/live": "Live bids on the draft board",
    "lineup": _KINDS["lineup_seen"],
    "waivers": _KINDS["waivers_seen"],
}
_STEPS = {
    "bids": "Auction bids",
    "draft": "Draft-day projections",
    "run": "Scheduled recordings",
    "check": "Looking up what is due",
    "settings": "League settings",
}
_SOURCES = {"sleeper": "Sleeper", "espn": "ESPN", "app": "This app"}
_PROVIDERS = {"sleeper": "Sleeper", "sleeper-mock": "Sleeper mock draft", "espn": "ESPN"}

_HTML = """\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Recordings</title>
<link rel="stylesheet" href="/app.css">
<style>
.discovered-list small {{ display: block; color: var(--muted); overflow-wrap: anywhere; }}
.card p {{ overflow-wrap: anywhere; }}
</style>
</head>
<body>
<div id="shell">
  <header id="switcher-bar"><a href="/" class="brand">FFDO</a></header>
  <main id="view">
    <div class="card">
      <h1>Recordings</h1>
      <p><a href="/api/recordings/export">Download</a></p>
      {body}
    </div>
  </main>
</div>
</body>
</html>
"""


@dataclass(frozen=True, slots=True)
class Failure:
    """Something that went wrong while recording. For a page, `page` says which one."""
    step: str
    league_key: str
    page: str
    reason: str  # in plain words
    at: datetime


def _time(stamp: str) -> str:
    return f"{datetime.fromisoformat(stamp):%Y-%m-%d %H:%M} UTC"


def _size(count: int) -> str:
    return f"{count / 1e6:.1f} MB" if count >= 1e6 else f"{count / 1e3:.0f} kB"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _day(text: str) -> str:
    day = date.fromisoformat(text)
    return f"{day:%b} {day.day}"


def _occasion(kind: str, slot: str) -> str:
    """What a slot's name stands for, or the name itself if it can't be read."""
    if kind in ("nfl_state", "draft_picks"):
        return ""  # there is only one, and its name would mean nothing
    try:
        if kind.endswith("_seen") or kind == "league_settings":
            datetime.fromisoformat(slot)
            return ""  # the time it was saved is shown anyway
        match slot.split(":", 3):
            case [_, day, picks] if kind == "draft_board":
                return f"{_day(day)}, after {_count(int(picks), 'pick')}"
            case ["season" | "evening", day]:
                return _day(day)
            case ["draft", _, day]:
                return f"Draft day, {_day(day)}"
            case ["kickoffs", _, week]:
                return f"Week {int(week[1:])}"
            case ["weekly", _, week, "fri"]:
                return f"Week {int(week[1:])}, Friday"
            case ["weekly", _, week, kickoff]:
                at = datetime.fromisoformat(kickoff)
                return f"Week {int(week[1:])}, before the {at:%b} {at.day} {at:%H:%M} UTC games"
    except ValueError:
        pass
    return slot


def explain(exc: Exception, source: str = "app") -> str:
    """Why something failed, without quoting the error, which can hold anything."""
    code = getattr(exc, "sqlite_errorcode", 0) & 0xFF  # the low byte is the primary code
    if code == sqlite3.SQLITE_FULL or getattr(exc, "errno", None) == errno.ENOSPC:
        return "The device has no free space left"
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return "The recordings file was busy"
    if isinstance(exc, sqlite3.Error):
        return "The recordings file could not be read or written"
    return _in_words(source, describe(exc))


def _reason(problem: Problem) -> str:
    if problem.status == "missed":
        return "The time to save it passed"
    return _in_words(problem.source, problem.detail)


def _in_words(source: str, detail: str) -> str:
    """What the few details that the recorder notes about an error mean."""
    name = _SOURCES.get(source, source)
    if detail == "MissingCredentialError":
        return "Connect ESPN again in the app"
    if status := re.fullmatch(r"\w+ (\d{3})", detail):
        return f"{name} answered with an error ({status[1]})"
    if re.fullmatch(r"\w*Timeout\w*", detail):
        return f"{name} did not answer in time"
    if detail == "RuntimeError" and source != "app":
        # All that is left of a timeout or lost connection once the retries are used up.
        return f"{name} could not be reached"
    if detail in ("EmptySourceError", "no kickoff times yet"):
        return f"{name} had nothing to give yet"
    return f"Something went wrong ({detail})"


def _league(league_key: str, names: dict[str, str]) -> str:
    """The league's name, or what its key tells when the user has removed it."""
    if names.get(league_key):
        return names[league_key]
    match league_key.split(":"):
        case [provider, _, season]:
            return f"{_PROVIDERS.get(provider, provider)} {season}"
    return league_key


def _entry(title: str, *details: str, badge: str = "") -> str:
    label = f' <span class="badge muted">{escape(badge)}</span>' if badge else ""
    return (f'<li><span class="lg-name">{escape(title)}</span>{label}'
            f"<small>{escape(' · '.join(filter(None, details)))}</small></li>")


def _item(row: Recording | Problem, names: dict[str, str], *notes: str, badge: str = "") -> str:
    return _entry(_KINDS.get(row.kind, row.kind), _SOURCES.get(row.source, row.source),
                  _league(row.league_key, names), _occasion(row.kind, row.slot), *notes,
                  badge=badge)


def _failure(failure: Failure, names: dict[str, str]) -> str:
    return _entry(_PAGES.get(failure.page) or _STEPS[failure.step], failure.reason,
                  _league(failure.league_key, names), _time(failure.at.isoformat()))


def _auction(auction: Auction, names: dict[str, str]) -> str:
    title = _league(auction.league_key, names) or f"Draft {auction.draft_id}"
    if auction.last_bid is None:
        return _entry(title, "No bids were saved, although the board was open during the auction",
                      badge="Missed")
    return _entry(title, f"{_count(auction.bids, 'bid')} saved",
                  f"last one {_time(auction.last_bid)}")


def _section(title: str, intro: str, items: list[str]) -> str:
    if not items:
        return ""
    return f'<h2>{title}</h2>{intro}<ul class="discovered-list">{"".join(items)}</ul>'


def _recordings(recorder: Recorder, path: Path, names: dict[str, str],
                now: datetime) -> tuple[str, str]:
    """A summary of the recordings file, and the lists of what is in it."""
    # Reading would create the file, and looking at the page must not.
    if not path.exists():
        return "Nothing recorded yet.", ""
    saved = recorder.store.index(_SHOWN)
    recent = [p for p in recorder.store.problems()
              if datetime.fromisoformat(p.updated_at) >= now - _PROBLEMS_FOR]
    # Those without bids first, then the latest.
    bidding = sorted(auctions(recorder.store), reverse=True,
                     key=lambda auction: (auction.last_bid is None, auction.last_bid or ""))
    summary = (f"Last saved {_time(saved[0].captured_at)}. "
               f"File size: {_size(path.stat().st_size)}." if saved else "Nothing recorded yet.")
    return summary, _section(
        "Not saved in the last 14 days",
        "<p>Missed: the time to save it has passed, so it stays missing.<br>"
        "Failed: the last try did not work. It is tried again while there is still time.</p>",
        [_item(p, names, _reason(p), _time(p.updated_at), badge=p.status.capitalize())
         for p in recent],
    ) + _section("Auction bids", "", [_auction(auction, names) for auction in bidding],
    ) + _section(f"Latest {_SHOWN} saved", "",
                 [_item(r, names, _time(r.captured_at)) for r in saved])


def _damaged(files: list[str]) -> str:
    if not files:
        return ""
    return ("<p>The recordings file was damaged, so a new one was started. The season so far, up "
            "to then, is in the damaged file, which the download leaves out. Keep it, because "
            "much of it can often be recovered. It is in the app's data folder: "
            f"{escape(', '.join(files))}</p>")


def render(recorder: Recorder, path: Path, now: datetime) -> str:
    status = ("The recorder is running." if recorder.running else
              "The recorder is not running, so nothing new is being saved.")
    names = recorder.attempt("look up the league names", recorder.league_names) or {}
    damaged = recorder.attempt("look for damaged files", set_aside_files, path) or []
    try:
        summary, lists = _recordings(recorder, path, names, now)
    except Exception as exc:
        recorder.warn(f"Could not read the recordings: {describe(exc)}")
        summary, lists = "The recordings can't be read right now. Try again in a minute.", ""
    # These are not in the file, so they show even when it can't be written or read.
    failures = [f for f in recorder.failures.copy().values() if now - f.at <= _PROBLEMS_FOR]
    went_wrong = _section(
        "Went wrong",
        "<p>Something may be missing from around these times. An entry goes away once the "
        "same thing works again, after 14 days, or when the app restarts.</p>",
        [_failure(f, names) for f in sorted(failures, key=lambda f: f.at, reverse=True)])
    return _HTML.format(
        body=f"<p>{status}</p><p>{summary}</p>{_damaged(damaged)}{went_wrong}{lists}")
