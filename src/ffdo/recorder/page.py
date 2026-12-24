"""The /recordings page: what was saved and what was not, for someone who is no developer."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

from ffdo.recorder.runner import _describe
from ffdo.recorder.store import Problem, Recording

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
    "nfl_state": "NFL season calendar",
    "kickoffs": "Game times",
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


def _time(stamp: str) -> str:
    return f"{datetime.fromisoformat(stamp):%Y-%m-%d %H:%M} UTC"


def _size(count: int) -> str:
    return f"{count / 1e6:.1f} MB" if count >= 1e6 else f"{count / 1e3:.0f} kB"


def _day(text: str) -> str:
    day = date.fromisoformat(text)
    return f"{day:%b} {day.day}"


def _occasion(kind: str, slot: str) -> str:
    """What a slot's name stands for, or the name itself if it can't be read."""
    if kind in ("nfl_state", "draft_picks"):
        return ""  # there is only one, and its name would mean nothing
    try:
        if kind.endswith("_seen"):
            datetime.fromisoformat(slot)
            return ""  # the time it was saved is shown anyway
        match slot.split(":", 3):
            case [_, picks] if kind == "draft_board":
                return f"after {int(picks)} pick{'' if int(picks) == 1 else 's'}"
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


def _reason(problem: Problem) -> str:
    """Why something was not saved, from the few details the recorder notes."""
    name, detail = _SOURCES.get(problem.source, problem.source), problem.detail
    if problem.status == "missed":
        return "The time to save it passed"
    if detail == "MissingCredentialError":
        return "Connect ESPN again in the app"
    if status := re.fullmatch(r"\w+ (\d{3})", detail):
        return f"{name} answered with an error ({status[1]})"
    if re.fullmatch(r"\w*Timeout\w*", detail):
        return f"{name} did not answer in time"
    if detail == "RuntimeError" and problem.source != "app":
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


def _item(row: Recording | Problem, names: dict[str, str], *notes: str, badge: str = "") -> str:
    details = " · ".join(filter(None, (
        _SOURCES.get(row.source, row.source), _league(row.league_key, names),
        _occasion(row.kind, row.slot), *notes)))
    label = f' <span class="badge muted">{escape(badge)}</span>' if badge else ""
    return (f'<li><span class="lg-name">{escape(_KINDS.get(row.kind, row.kind))}</span>{label}'
            f"<small>{escape(details)}</small></li>")


def _section(title: str, intro: str, items: list[str]) -> str:
    if not items:
        return ""
    return f'<h2>{title}</h2>{intro}<ul class="discovered-list">{"".join(items)}</ul>'


def _contents(recorder: Recorder, path: Path, now: datetime) -> str:
    try:
        # Reading would create the file, and looking at the page must not.
        if not path.exists():
            return "<p>Nothing recorded yet.</p>"
        saved = recorder.store.index(_SHOWN)
        problems = recorder.store.problems()
        size = _size(path.stat().st_size)
    except Exception as exc:
        recorder.warn(f"Could not read the recordings: {_describe(exc)}")
        return "<p>The recordings can't be read right now. Try again in a minute.</p>"

    names = recorder.attempt("look up the league names", recorder.league_names) or {}
    since = now - _PROBLEMS_FOR
    recent = [p for p in problems if datetime.fromisoformat(p.updated_at) >= since]
    summary = (f"Last saved {_time(saved[0].captured_at)}. File size: {size}." if saved
               else "Nothing recorded yet.")
    return f"<p>{summary}</p>" + _section(
        "Not saved in the last 14 days",
        "<p>Missed: the time to save it has passed, so it stays missing.<br>"
        "Failed: the last try did not work. It is tried again while there is still time.</p>",
        [_item(p, names, _reason(p), _time(p.updated_at), badge=p.status.capitalize())
         for p in recent],
    ) + _section(f"Latest {_SHOWN} saved", "",
                 [_item(r, names, _time(r.captured_at)) for r in saved])


def render(recorder: Recorder, path: Path, now: datetime) -> str:
    status = ("The recorder is running." if recorder.running else
              "The recorder is not running, so nothing new is being saved.")
    return _HTML.format(body=f"<p>{status}</p>{_contents(recorder, path, now)}")
